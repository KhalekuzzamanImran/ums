import base64
import json
import re
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from .models import EntitlementPlan, Installation, Issuance, LicenseTrustSnapshot


@transaction.atomic
def issue(*, actor, installation_pk, plan_pk, request_id, expires_at, key_id, signer, activation=None):
    if not actor.is_active or not actor.has_perm("licensing.sign_license"):
        raise PermissionDenied
    installation = Installation.objects.select_for_update().get(pk=installation_pk)
    if not installation.active or not installation.customer.active:
        raise PermissionDenied
    if activation is not None and (activation["installation_id"], activation["tenant_id"]) != (
        str(installation.installation_id), str(installation.tenant_id)
    ):
        raise PermissionDenied
    previous = installation.issuance_set.order_by("-sequence").first()
    recorded = Issuance.objects.filter(request_id=request_id).first()
    if recorded:
        if (recorded.operator_id, recorded.installation_id, recorded.plan_id,
            json.loads(recorded.payload)["expires_at"]) != (actor.pk, installation.pk, plan_pk, expires_at):
            raise ValueError("Request identity conflicts with an earlier issuance.")
        return recorded
    if activation is not None and activation["last_sequence"] != (previous.sequence if previous else None):
        raise ValueError("Activation sequence does not match vendor history.")
    trust = LicenseTrustSnapshot.objects.filter(installation=installation).first()
    if trust:
        keys = json.loads(bytes(trust.payload))["keys"]
        registered = keys.get(key_id)
        public_key = base64.b64encode(signer.public_key().public_bytes_raw()).decode()
        if not registered or registered["state"] != "ACTIVE" or registered["public_key"] != public_key:
            raise ValueError("This signing key is not active for the installation.")
    plan = EntitlementPlan.objects.get(pk=plan_pk)
    now = int(timezone.now().timestamp())
    if type(expires_at) is not int or not now < expires_at < 2**53:
        raise ValueError("Expiration must be a future Unix timestamp.")
    for codes in (plan.modules, plan.features):
        if (not isinstance(codes, list) or
            any(not isinstance(code, str) or not re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*", code) for code in codes)
            or len(set(codes)) != len(codes)):
            raise ValueError("Invalid entitlement codes.")
    data = dict(version=1, algorithm="Ed25519", key_id=key_id, license_id=str(uuid4()),
                installation_id=str(installation.installation_id), tenant_id=str(installation.tenant_id),
                sequence=previous.sequence + 1 if previous else 1, issued_at=now, not_before=now,
                expires_at=expires_at, modules=sorted(plan.modules), features=sorted(plan.features),
                device_capacity=plan.device_capacity, collector_capacity=plan.collector_capacity)
    payload = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("ascii")
    if len(payload) > 65536:
        raise ValueError("License payload exceeds the verifier limit.")
    return Issuance.objects.create(installation=installation, plan=plan, operator=actor,
                                   request_id=request_id, sequence=data["sequence"], key_id=key_id,
                                   payload=payload, signature=signer.sign(payload))


def response(record):
    return {"version": 1, "payload": base64.b64encode(record.payload).decode("ascii"),
            "signature": base64.b64encode(record.signature).decode("ascii")}
