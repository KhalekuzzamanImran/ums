"""Vendor licensing workflows shared by the machine API, the console and the CLI.

Every signed document goes through ``issuance.issue`` (installation lock, idempotent
request identifiers, sequence continuity). This module adds the surrounding records:
activation history, audit events, catalog validation, signing-key metadata and the
installation-originated online request queue.

Not implemented (LIC-A04, vendor policy pending): revocation distribution, key trust
transitions and rotation, reinstatement, grace periods and licensing continuity.
"""

import base64
import hashlib
import re
import secrets
from dataclasses import dataclass

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.db import IntegrityError, transaction
from django.utils import timezone

from .activation import parse_request
from .issuance import issue, response
from .models import (
    CODE_PATTERN,
    ActivationRecord,
    AuditEvent,
    EntitlementPlan,
    Installation,
    InstallationCredential,
    Issuance,
    OnlineActivationRequest,
    ProductFeature,
    ProductModule,
    SigningKey,
)
from .signing import SignerUnavailable, configured_signer


def audit(actor, action, target="", **detail):
    AuditEvent.objects.create(actor=actor, action=action, target=str(target), detail=detail)


def token_digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass
class Outcome:
    status: int
    message: str = ""
    issuance: Issuance | None = None
    replayed: bool = False

    @property
    def ok(self):
        return self.status == 200

    def body(self):
        if self.ok:
            return {"sequence": self.issuance.sequence, "response": response(self.issuance)}
        return {"error": self.message}


def process_activation(*, actor, raw, request_id, plan_pk, expires_at, channel, signer=configured_signer):
    """Validate an offline activation or renewal request and issue its signed response."""
    digest = hashlib.sha256(raw).hexdigest()
    try:
        activation = parse_request(raw)
    except ValueError as exc:
        audit(actor, "activation.rejected", reason=str(exc), request_digest=digest, channel=channel)
        return Outcome(400, str(exc))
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
        audit(actor, "activation.unknown_installation", request_digest=digest, channel=channel)
        return Outcome(404, "No registered installation matches this binding.")
    try:
        key_id, key = signer()
    except SignerUnavailable:
        ActivationRecord.objects.create(installation=installation, outcome="SIGNER_UNAVAILABLE", **record)
        return Outcome(503, "Signing is unavailable. Retry with the same request ID.")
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
                signer=key,
                activation=activation,
            )
    except PermissionDenied:
        ActivationRecord.objects.create(installation=installation, outcome="DENIED", **record)
        audit(actor, "activation.denied", installation.installation_id, request_digest=digest, channel=channel)
        return Outcome(403, "Not authorized to sign for this installation.")
    except ObjectDoesNotExist:
        return Outcome(404, "Unknown entitlement plan.")
    except ValueError as exc:
        ActivationRecord.objects.create(installation=installation, outcome="CONFLICT", **record)
        audit(actor, "activation.conflict", installation.installation_id, reason=str(exc), channel=channel)
        return Outcome(409, str(exc))
    ActivationRecord.objects.create(
        installation=installation, issuance=issued, outcome="REPLAYED" if replayed else "ISSUED", **record
    )
    audit(
        actor,
        "license.replayed" if replayed else "license.issued",
        installation.installation_id,
        sequence=issued.sequence,
        key_id=issued.key_id,
        request_id=str(request_id),
        operation=activation["operation"],
        channel=channel,
    )
    return Outcome(200, issuance=issued, replayed=replayed)


# Catalog and plans -------------------------------------------------------------------


def validate_plan_codes(modules, features):
    """Plans may reference only active catalog codes; features need their module."""
    errors = []
    for codes in (modules, features):
        if len(set(codes)) != len(codes):
            errors.append("Codes must not repeat.")
        if any(not re.fullmatch(CODE_PATTERN, code) for code in codes):
            errors.append("Codes must be lowercase dotted identifiers.")
    known_modules = set(ProductModule.objects.filter(active=True, code__in=modules).values_list("code", flat=True))
    if missing := sorted(set(modules) - known_modules):
        errors.append(f"Unknown or inactive modules: {', '.join(missing)}.")
    rows = dict(
        ProductFeature.objects.filter(active=True, code__in=features).values_list("code", "module__code")
    )
    if missing := sorted(set(features) - set(rows)):
        errors.append(f"Unknown or inactive features: {', '.join(missing)}.")
    if orphans := sorted(code for code, module in rows.items() if module not in modules):
        errors.append(f"Features outside the plan's modules: {', '.join(orphans)}.")
    return errors


# Signing-key metadata ------------------------------------------------------------------


def public_key_metadata(public_key):
    raw = public_key.public_bytes_raw()
    return base64.b64encode(raw).decode("ascii"), hashlib.sha256(raw).hexdigest()


def configured_key_metadata(signer=configured_signer):
    """Key ID and public fingerprint of the mounted signer, or None. Never the private key."""
    try:
        key_id, key = signer()
    except SignerUnavailable:
        return None
    encoded, fingerprint = public_key_metadata(key.public_key())
    return {"key_id": key_id, "public_key": encoded, "fingerprint": fingerprint}


def register_signing_key(*, actor, key_id, public_key, notes=""):
    if not actor.has_perm("licensing.add_signingkey"):
        raise PermissionDenied
    if not 1 <= len(key_id) <= 80 or not re.fullmatch(r"[A-Za-z0-9._-]+", key_id):
        raise ValueError("Key IDs use letters, digits, dot, dash and underscore.")
    try:
        raw = base64.b64decode(public_key, validate=True)
        parsed = Ed25519PublicKey.from_public_bytes(raw)
    except ValueError as exc:
        raise ValueError("Provide a base64 raw 32-byte Ed25519 public key.") from exc
    encoded, fingerprint = public_key_metadata(parsed)
    try:
        with transaction.atomic():
            key = SigningKey.objects.create(
                key_id=key_id, public_key=encoded, fingerprint=fingerprint, notes=notes, registered_by=actor
            )
    except IntegrityError as exc:
        raise ValueError("That key ID is already registered.") from exc
    audit(actor, "signing_key.registered", key_id, fingerprint=fingerprint)
    return key


def verification_keys_document():
    """The ``LICENSE_VERIFICATION_KEYS`` JSON map an installation configures (public keys only)."""
    return {key.key_id: key.public_key for key in SigningKey.objects.order_by("key_id")}


# License state (factual; no grace or continuity policy) ---------------------------------


def license_state(issuance, now=None, latest_sequence=None):
    now = int((now or timezone.now()).timestamp())
    document = issuance.document
    if latest_sequence is not None and issuance.sequence < latest_sequence:
        return "SUPERSEDED"
    if now < document["not_before"]:
        return "NOT_YET_VALID"
    if now >= document["expires_at"]:
        return "EXPIRED"
    return "CURRENT"


# Installation credentials and the online request queue ----------------------------------


def create_installation_credential(*, actor, installation):
    if not actor.has_perm("licensing.add_installationcredential"):
        raise PermissionDenied
    token = secrets.token_urlsafe(32)
    credential = InstallationCredential.objects.create(
        installation=installation, digest=token_digest(token), created_by=actor
    )
    audit(actor, "installation_credential.created", installation.installation_id, credential=credential.pk)
    return token


def installation_for_token(token):
    if not 32 <= len(token) <= 128:
        return None
    credential = (
        InstallationCredential.objects.select_related("installation", "installation__customer")
        .filter(digest=token_digest(token), active=True)
        .first()
    )
    if credential is None or not credential.installation.active or not credential.installation.customer.active:
        return None
    InstallationCredential.objects.filter(pk=credential.pk).update(last_used_at=timezone.now())
    return credential.installation


def submit_online_request(*, installation, raw, request_id):
    """Queue an installation's own activation request. Retries with one request ID are idempotent."""
    activation = parse_request(raw)
    if (activation["installation_id"], activation["tenant_id"]) != (
        str(installation.installation_id),
        str(installation.tenant_id),
    ):
        raise PermissionDenied
    existing = OnlineActivationRequest.objects.filter(request_id=request_id).first()
    digest = hashlib.sha256(raw).hexdigest()
    if existing:
        if existing.installation_id != installation.pk or existing.request_digest != digest:
            raise ValueError("Request identity conflicts with an earlier submission.")
        return existing, False
    try:
        with transaction.atomic():
            queued = OnlineActivationRequest.objects.create(
                installation=installation,
                request_id=request_id,
                raw=raw.decode("utf-8"),
                request_digest=digest,
                operation=activation["operation"],
                last_sequence=activation["last_sequence"],
            )
    except IntegrityError:
        return submit_online_request(installation=installation, raw=raw, request_id=request_id)
    audit(None, "online_request.submitted", installation.installation_id, request_id=str(request_id))
    return queued, True


def review_online_request(*, actor, pk, approve, plan_pk=None, expires_at=None, reason="", signer=configured_signer):
    if not actor.has_perm("licensing.review_onlineactivationrequest"):
        raise PermissionDenied
    # The row lock is held across the decision, so approval and rejection cannot interleave.
    with transaction.atomic():
        queued = OnlineActivationRequest.objects.select_for_update().get(pk=pk)
        if queued.status != OnlineActivationRequest.PENDING:
            raise ValueError("This request has already been reviewed.")
        if not approve:
            queued.status, queued.reason = OnlineActivationRequest.REJECTED, reason[:200]
            queued.reviewed_by, queued.reviewed_at = actor, timezone.now()
            queued.save()
            audit(actor, "online_request.rejected", queued.installation.installation_id, reason=reason[:200])
            return Outcome(200)
        # The queued request ID is the issuance request ID, so approval is idempotent.
        outcome = process_activation(
            actor=actor,
            raw=queued.raw.encode("utf-8"),
            request_id=queued.request_id,
            plan_pk=plan_pk,
            expires_at=expires_at,
            channel="online",
            signer=signer,
        )
        if outcome.ok:
            queued.status, queued.issuance = OnlineActivationRequest.ISSUED, outcome.issuance
            queued.reviewed_by, queued.reviewed_at = actor, timezone.now()
            queued.save()
    return outcome

