"""Authenticated vendor activation API.

A vendor operator (or vendor-side automation acting for one) submits the customer
installation's offline activation request. The request is parsed without trust,
bound to a registered installation, and answered with a signed license document
from the existing idempotent issuance service. Credentials are machine tokens sent
as ``Authorization: Vendor <token>``; only their SHA-256 digest is stored.

Revocation distribution, key trust transitions, reinstatement and grace periods are
vendor policy decisions and are intentionally not implemented here.
"""

import hashlib
import hmac
import json
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .activation import parse_request
from .issuance import issue, response
from .models import ActivationRecord, ApiCredential, AuditEvent, Installation, Issuance
from .signing import SignerUnavailable, configured_signer

MAX_BODY = 16384


def token_digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _error(status, message):
    return JsonResponse({"error": message}, status=status)


def _credential(request):
    header = request.headers.get("Authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme != "Vendor" or not 32 <= len(token) <= 128:
        return None
    digest = token_digest(token)
    credential = (
        ApiCredential.objects.select_related("operator").filter(digest=digest, active=True).first()
    )
    # The lookup is by digest; compare again in constant time before trusting it.
    if credential is None or not hmac.compare_digest(credential.digest, digest):
        return None
    if not credential.operator.is_active:
        return None
    ApiCredential.objects.filter(pk=credential.pk).update(last_used_at=timezone.now())
    return credential


def _audit(actor, action, target="", **detail):
    AuditEvent.objects.create(actor=actor, action=action, target=target, detail=detail)


@csrf_exempt  # Token-authenticated machine API: no cookies or browser session.
@require_POST
def activate(request):
    if not request.is_secure() and not settings.VENDOR_ALLOW_INSECURE_API:
        return _error(403, "HTTPS is required.")
    if len(request.body) > MAX_BODY:
        return _error(413, "Request body is too large.")
    credential = _credential(request)
    if credential is None:
        return _error(401, "A valid vendor credential is required.")
    actor = credential.operator
    try:
        body = json.loads(request.body)
        raw = body["activation_request"].encode("utf-8")
        request_id = UUID(body["request_id"])
        plan_pk, expires_at = body["plan"], body["expires_at"]
        if type(plan_pk) is not int or type(expires_at) is not int:
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError):
        return _error(400, "Provide activation_request, request_id, plan and expires_at.")
    digest = hashlib.sha256(raw).hexdigest()
    try:
        activation = parse_request(raw)
    except ValueError as exc:
        _audit(actor, "activation.rejected", reason=str(exc), request_digest=digest)
        return _error(400, str(exc))
    record = dict(
        operator=actor,
        request_digest=digest,
        request_id=request_id,
        operation=activation["operation"],
        last_sequence=activation["last_sequence"],
    )
    installation = Installation.objects.filter(
        installation_id=activation["installation_id"], tenant_id=activation["tenant_id"]
    ).first()
    if installation is None:
        ActivationRecord.objects.create(outcome="UNKNOWN_INSTALLATION", **record)
        _audit(actor, "activation.unknown_installation", request_digest=digest)
        return _error(404, "No registered installation matches this binding.")
    try:
        key_id, signer = configured_signer()
    except SignerUnavailable:
        ActivationRecord.objects.create(
            installation=installation, outcome="SIGNER_UNAVAILABLE", **record
        )
        return _error(503, "Signing is unavailable. Retry with the same request_id.")
    replayed = Issuance.objects.filter(request_id=request_id).exists()
    try:
        with transaction.atomic():
            issued = issue(
                actor=actor,
                installation_pk=installation.pk,
                plan_pk=plan_pk,
                request_id=request_id,
                expires_at=expires_at,
                key_id=key_id,
                signer=signer,
                activation=activation,
            )
    except PermissionDenied:
        ActivationRecord.objects.create(installation=installation, outcome="DENIED", **record)
        _audit(actor, "activation.denied", str(installation.installation_id), request_digest=digest)
        return _error(403, "Not authorized to sign for this installation.")
    except ObjectDoesNotExist:
        return _error(404, "Unknown entitlement plan.")
    except ValueError as exc:
        ActivationRecord.objects.create(installation=installation, outcome="CONFLICT", **record)
        _audit(actor, "activation.conflict", str(installation.installation_id), reason=str(exc))
        return _error(409, str(exc))
    ActivationRecord.objects.create(
        installation=installation,
        issuance=issued,
        outcome="REPLAYED" if replayed else "ISSUED",
        **record,
    )
    _audit(
        actor,
        "license.replayed" if replayed else "license.issued",
        str(installation.installation_id),
        sequence=issued.sequence,
        key_id=issued.key_id,
        request_id=str(request_id),
    )
    return JsonResponse({"sequence": issued.sequence, "response": response(issued)})
