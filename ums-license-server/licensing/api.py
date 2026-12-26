"""Authenticated vendor activation API.

A vendor operator (or vendor-side automation acting for one) submits the customer
installation's offline activation request. The request is parsed without trust,
bound to a registered installation, and answered with a signed license document
from the existing idempotent issuance service. Credentials are machine tokens sent
as ``Authorization: Vendor <token>``; only their SHA-256 digest is stored.

"""

import hmac
import json
from uuid import UUID

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .models import ApiCredential, LicenseTrustSnapshot, OnlineActivationRequest
from .trust import envelope
from .workflows import installation_for_token, process_activation, submit_online_request, token_digest

MAX_BODY = 16384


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
    outcome = process_activation(
        actor=actor,
        raw=raw,
        request_id=request_id,
        plan_pk=plan_pk,
        expires_at=expires_at,
        channel="api",
    )
    return JsonResponse(outcome.body(), status=outcome.status)


def _secure(request):
    return request.is_secure() or settings.VENDOR_ALLOW_INSECURE_API


def _installation(request):
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    return installation_for_token(token) if scheme == "Installation" else None


@csrf_exempt  # Installation-token machine API: no cookies or browser session.
@require_POST
def submit_online_activation(request):
    """An installation queues its own activation or renewal request for vendor review."""
    if not _secure(request):
        return _error(403, "HTTPS is required.")
    if len(request.body) > MAX_BODY:
        return _error(413, "Request body is too large.")
    installation = _installation(request)
    if installation is None:
        return _error(401, "A valid installation credential is required.")
    try:
        body = json.loads(request.body)
        raw = body["activation_request"].encode("utf-8")
        request_id = UUID(body["request_id"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return _error(400, "Provide activation_request and request_id.")
    try:
        queued, created = submit_online_request(installation=installation, raw=raw, request_id=request_id)
    except PermissionDenied:
        return _error(403, "The request does not match this installation.")
    except ValueError as exc:
        return _error(409 if "conflicts" in str(exc) else 400, str(exc))
    return JsonResponse(_online_body(queued), status=202 if created else 200)


@require_GET
def online_activation_status(request, request_id):
    if not _secure(request):
        return _error(403, "HTTPS is required.")
    installation = _installation(request)
    if installation is None:
        return _error(401, "A valid installation credential is required.")
    queued = OnlineActivationRequest.objects.filter(installation=installation, request_id=request_id).first()
    if queued is None:  # Other installations' requests are indistinguishable from unknown ones.
        return _error(404, "Unknown request.")
    return JsonResponse(_online_body(queued))


@require_GET
def installation_trust(request):
    if not _secure(request):
        return _error(403, "HTTPS is required.")
    installation = _installation(request)
    if installation is None:
        return _error(401, "A valid installation credential is required.")
    snapshot = LicenseTrustSnapshot.objects.filter(installation=installation).first()
    if snapshot is None:
        return _error(404, "No trust snapshot has been published for this installation.")
    response = JsonResponse(envelope(snapshot))
    response["Cache-Control"] = "private, no-store"
    return response


def _online_body(queued):
    from .issuance import response

    body = {"request_id": str(queued.request_id), "status": queued.status, "operation": queued.operation}
    if queued.status == OnlineActivationRequest.ISSUED:
        body.update(sequence=queued.issuance.sequence, response=response(queued.issuance))
    elif queued.status == OnlineActivationRequest.REJECTED:
        body["reason"] = queued.reason
    return body
