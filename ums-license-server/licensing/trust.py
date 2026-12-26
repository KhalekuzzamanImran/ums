"""Vendor publication for the Common UMS version 1 trust snapshot."""

import base64
import json
import re
from uuid import UUID

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from .models import AuditEvent, Installation, Issuance, LicenseTrustSnapshot, SigningKey
from .signing import configured_trust_signer

KEY_ID = re.compile(r"[A-Za-z0-9_.-]{1,80}")
MAX_PAYLOAD = 65536


def envelope(record):
    return {
        "version": 1,
        "payload": base64.b64encode(record.payload).decode(),
        "signature": base64.b64encode(record.signature).decode(),
    }


@transaction.atomic
def publish_trust(
    *,
    actor,
    installation_pk,
    activate_keys=(),
    retire_keys=(),
    license_id=None,
    license_state=None,
    reason="",
    signer=configured_trust_signer,
):
    if not actor.is_active or not actor.has_perm("licensing.publish_license_trust"):
        raise PermissionDenied("Vendor trust publication permission required.")
    if set(activate_keys) & set(retire_keys):
        raise ValueError(
            "A signing key cannot be activated and retired in one snapshot."
        )
    if not (activate_keys or retire_keys or license_id):
        raise ValueError("Choose a trust change to publish.")
    installation = Installation.objects.select_for_update().get(pk=installation_pk)
    previous = LicenseTrustSnapshot.objects.filter(installation=installation).first()
    earlier = json.loads(bytes(previous.payload)) if previous else {}
    keys = earlier.get("keys", {})
    statuses = earlier.get("license_status", {})
    root_id, root = signer()
    if not KEY_ID.fullmatch(root_id):
        raise ValueError("Invalid trust root key ID.")
    for key_id in activate_keys:
        if not KEY_ID.fullmatch(key_id) or key_id in keys:
            raise ValueError("Activate a newly registered key ID.")
        registered = SigningKey.objects.get(key_id=key_id)
        raw_key = base64.b64decode(registered.public_key, validate=True)
        Ed25519PublicKey.from_public_bytes(raw_key)
        if any(base64.b64decode(row["public_key"]) == raw_key for row in keys.values()):
            raise ValueError("Signing key material cannot be published under multiple IDs.")
        if raw_key == root.public_key().public_bytes_raw():
            raise ValueError("Trust roots and license signing keys must be distinct.")
        keys[key_id] = {
            "public_key": base64.b64encode(raw_key).decode(),
            "state": "ACTIVE",
        }
    for key_id in retire_keys:
        if key_id not in keys or keys[key_id]["state"] != "ACTIVE":
            raise ValueError("Only active license signing keys can be retired.")
        keys[key_id]["state"] = "RETIRED"
    if not 1 <= len(keys) <= 100:
        raise ValueError("Publish between one and one hundred signing keys.")
    if any(
        base64.b64decode(row["public_key"]) == root.public_key().public_bytes_raw()
        for row in keys.values()
    ):
        raise ValueError("Trust roots and license signing keys must be distinct.")
    if license_id is not None:
        _change_license(installation, statuses, license_id, license_state, reason)
    sequence = 1 if previous is None else previous.sequence + 1
    issued_at = int(timezone.now().timestamp())
    if issued_at < earlier.get("issued_at", 0):
        raise ValueError("Vendor clock is behind the last trust publication.")
    document = {
        "version": 1,
        "kind": "common-ums-trust",
        "algorithm": "Ed25519",
        "root_key_id": root_id,
        "installation_id": str(installation.installation_id),
        "tenant_id": str(installation.tenant_id),
        "sequence": sequence,
        "issued_at": issued_at,
        "keys": keys,
        "license_status": statuses,
    }
    payload = json.dumps(
        document, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    ).encode()
    if len(payload) > MAX_PAYLOAD:
        raise ValueError("This trust snapshot exceeds the wire limit.")
    record = LicenseTrustSnapshot.objects.create(
        installation=installation,
        sequence=sequence,
        payload=payload,
        signature=root.sign(payload),
        operator=actor,
    )
    AuditEvent.objects.create(
        actor=actor,
        action="TRUST_PUBLISHED",
        target=str(installation.installation_id),
        detail={
            "tenant_id": str(installation.tenant_id),
            "sequence": sequence,
            "root_key_id": root_id,
            "activated_keys": list(activate_keys),
            "retired_keys": list(retire_keys),
            "license_id": str(license_id) if license_id else None,
            "license_state": license_state,
            "reason": reason,
        },
    )
    return record


def _change_license(installation, statuses, license_id, state, reason):
    if state not in ("REVOKED", "REINSTATED") or not 1 <= len(reason.strip()) <= 200:
        raise ValueError("License changes require a supported state and a reason.")
    binding = str(UUID(str(license_id)))
    issuance = next(
        (
            row
            for row in Issuance.objects.filter(installation=installation)
            .only("payload", "sequence")
            .iterator()
            if row.document["license_id"] == binding
        ),
        None,
    )
    if issuance is None:
        raise ValueError("The license was not issued for this installation and tenant.")
    previous = statuses.get(binding)
    if state == "REINSTATED" and (previous is None or previous["state"] != "REVOKED"):
        raise ValueError("Only a revoked license may be reinstated.")
    if previous is not None and previous["state"] == state:
        raise ValueError("The license is already in the requested trust state.")
    statuses[binding] = {
        "scope": "LICENSE",
        "license_sequence": issuance.sequence,
        "state": state,
        "reason": reason.strip(),
    }
