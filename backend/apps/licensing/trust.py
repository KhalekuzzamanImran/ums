"""Verification of version 1 installation-scoped vendor trust snapshots."""

import base64
import json
import re
from uuid import UUID

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

KID = re.compile(r"[A-Za-z0-9_.-]{1,80}")
SNAPSHOT_FIELDS = {
    "version",
    "kind",
    "algorithm",
    "root_key_id",
    "installation_id",
    "tenant_id",
    "sequence",
    "issued_at",
    "keys",
    "license_status",
}


def trust_document(raw, *, roots, installation_id, tenant_id, now):
    from apps.licensing.exchange import parse_activation_response

    payload, signature = parse_activation_response(raw)
    try:
        doc = json.loads(payload)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Malformed licensing trust document.") from exc
    if not isinstance(doc, dict) or doc.keys() != SNAPSHOT_FIELDS:
        raise ValueError("Unexpected licensing trust fields.")
    if (
        type(doc["version"]) is not int
        or doc["version"] != 1
        or doc["kind"] != "common-ums-trust"
        or doc["algorithm"] != "Ed25519"
    ):
        raise ValueError("Unsupported trust document kind or version.")
    root_id = doc["root_key_id"]
    if not isinstance(root_id, str) or not KID.fullmatch(root_id) or root_id not in roots:
        raise ValueError("Unknown licensing trust root.")
    try:
        roots[root_id].verify(signature, payload)
    except InvalidSignature as exc:
        raise ValueError("Invalid licensing trust signature.") from exc
    if (
        payload
        != json.dumps(doc, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
    ):
        raise ValueError("Licensing trust is not in canonical form.")
    if doc["installation_id"] != str(installation_id) or doc["tenant_id"] != str(tenant_id):
        raise ValueError("Licensing trust belongs to another installation or tenant.")
    if not _sequence(doc["sequence"]) or type(doc["issued_at"]) is not int:
        raise ValueError("Invalid licensing trust sequence or issue time.")
    if not 0 < doc["issued_at"] <= now + 300:
        raise ValueError("Licensing trust issue time is outside the allowed clock window.")
    _validate_keys(doc["keys"])
    root_material = {base64.b64encode(key.public_bytes_raw()).decode() for key in roots.values()}
    if any(entry["public_key"] in root_material for entry in doc["keys"].values()):
        raise ValueError("Trust roots and license signing keys must be distinct.")
    _validate_license_status(doc["license_status"])
    return doc, payload, signature


def _sequence(value):
    return type(value) is int and 0 < value < 2**53


def _validate_keys(keys):
    if not isinstance(keys, dict) or not keys or len(keys) > 100:
        raise ValueError("Invalid trusted signing key inventory.")
    seen = set()
    for identity, row in keys.items():
        if not KID.fullmatch(identity) or not isinstance(row, dict):
            raise ValueError("Invalid signing key ID or metadata.")
        if row.keys() != {"public_key", "state"} or row["state"] not in ("ACTIVE", "RETIRED"):
            raise ValueError("Invalid signing key state.")
        encoded = row["public_key"]
        if not isinstance(encoded, str):
            raise ValueError("Invalid signing key encoding.")
        value = base64.b64decode(encoded, validate=True)
        if base64.b64encode(value).decode() != encoded:
            raise ValueError("Signing key encoding must be canonical.")
        Ed25519PublicKey.from_public_bytes(value)
        if value in seen:
            raise ValueError("Signing key material cannot be published under multiple IDs.")
        seen.add(value)


def _validate_license_status(statuses):
    if not isinstance(statuses, dict):
        raise ValueError("Invalid license revocation inventory.")
    for identity, row in statuses.items():
        if not isinstance(row, dict) or row.keys() != {
            "scope",
            "license_sequence",
            "state",
            "reason",
        }:
            raise ValueError("Unexpected license revocation fields.")
        if (
            row["scope"] != "LICENSE"
            or str(UUID(identity)) != identity
            or not _sequence(row["license_sequence"])
        ):
            raise ValueError("Invalid license revocation binding.")
        if row["state"] not in ("REVOKED", "REINSTATED"):
            raise ValueError("Unsupported license revocation state.")
        if not isinstance(row["reason"], str) or not 1 <= len(row["reason"].strip()) <= 200:
            raise ValueError("License trust changes require a reason.")


def assert_continuity(previous, current):
    if current["issued_at"] < previous["issued_at"]:
        raise ValueError("The licensing trust issue time would roll back.")
    for identity, old in previous["keys"].items():
        new = current["keys"].get(identity)
        if new is None or new["public_key"] != old["public_key"]:
            raise ValueError("Signing key IDs and material cannot be removed or replaced.")
        if old["state"] == "RETIRED" and new["state"] != "RETIRED":
            raise ValueError("A retired signing key cannot be reactivated.")
    for identity, old in previous["license_status"].items():
        new = current["license_status"].get(identity)
        if new is None or new["license_sequence"] != old["license_sequence"]:
            raise ValueError("A license status record cannot be removed or rebound.")
    if current["sequence"] == previous["sequence"] + 1:
        for identity in current["license_status"].keys() - previous["license_status"].keys():
            if current["license_status"][identity]["state"] != "REVOKED":
                raise ValueError("Reinstatement requires a prior revocation.")


def snapshot_keys(document):
    return {
        identity: Ed25519PublicKey.from_public_bytes(base64.b64decode(row["public_key"]))
        for identity, row in document["keys"].items()
        if row["state"] == "ACTIVE"
    }


def is_revoked(document, license_id, sequence):
    status = document["license_status"].get(str(license_id))
    return bool(status and (status["license_sequence"] != sequence or status["state"] == "REVOKED"))
