"""Vendor signature verification. Trust keys are supplied by the installation."""

import base64
import json
from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from apps.capabilities.registry import CODE
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

FIELDS = {
    "version",
    "algorithm",
    "key_id",
    "license_id",
    "installation_id",
    "tenant_id",
    "sequence",
    "issued_at",
    "not_before",
    "expires_at",
    "modules",
    "features",
    "device_capacity",
    "collector_capacity",
}


@dataclass(frozen=True, slots=True)
class VerifiedLicense:
    license_id: UUID
    tenant_id: UUID
    sequence: int
    issued_at: int
    not_before: int
    expires_at: int
    modules: frozenset[str]
    features: frozenset[str]
    device_capacity: int
    collector_capacity: int


def verification_keys(raw):
    configured = json.loads(raw)
    if not isinstance(configured, dict):
        raise ValueError("License keys must be a mapping of key identifiers to public keys.")
    return {
        name: Ed25519PublicKey.from_public_bytes(base64.b64decode(value, validate=True))
        for name, value in configured.items()
    }


def _no_duplicate_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate license document field.")
        result[key] = value
    return result


def _codes(values):
    if not isinstance(values, list) or any(
        not isinstance(code, str) or not CODE.fullmatch(code) for code in values
    ):
        raise ValueError("Invalid entitlement codes.")
    if len(set(values)) != len(values):
        raise ValueError("Duplicate entitlement codes.")
    return frozenset(values)


def verify_license(
    payload: bytes,
    signature: bytes,
    *,
    trusted_keys: Mapping[str, Ed25519PublicKey],
    installation_id: UUID,
) -> VerifiedLicense:
    if len(payload) > 65536 or len(signature) != 64:
        raise ValueError("Invalid signed license size.")
    try:
        data = json.loads(payload.decode("utf-8"), object_pairs_hook=_no_duplicate_fields)
    except (UnicodeDecodeError, RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("Malformed license document.") from exc
    if not isinstance(data, dict) or data.keys() != FIELDS:
        raise ValueError("Invalid license fields.")
    if type(data["version"]) is not int or data["version"] != 1 or data["algorithm"] != "Ed25519":
        raise ValueError("Unsupported license version or algorithm.")
    key_id = data["key_id"]
    key = trusted_keys.get(key_id) if isinstance(key_id, str) else None
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError("Untrusted license verification key.")
    try:
        key.verify(signature, payload)
    except InvalidSignature as exc:
        raise ValueError("Invalid license signature.") from exc
    for field in ("license_id", "installation_id", "tenant_id"):
        try:
            if not isinstance(data[field], str) or str(UUID(data[field])) != data[field]:
                raise ValueError
        except ValueError as exc:
            raise ValueError(f"Invalid {field}.") from exc
    if UUID(data["installation_id"]) != installation_id:
        raise ValueError("License belongs to another installation.")
    numeric_fields = (
        "sequence",
        "issued_at",
        "not_before",
        "expires_at",
        "device_capacity",
        "collector_capacity",
    )
    if any(
        type(data[field]) is not int or not 0 <= data[field] < 2**53 for field in numeric_fields
    ):
        raise ValueError("Invalid license sequence, validity or capacity.")
    if not data["issued_at"] <= data["not_before"] < data["expires_at"] or data["sequence"] == 0:
        raise ValueError("Invalid license validity interval or sequence.")
    modules, features = _codes(data["modules"]), _codes(data["features"])
    canonical = json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    if canonical.encode("ascii") != payload:
        raise ValueError("License data is not in canonical version 1 form.")
    return VerifiedLicense(
        license_id=UUID(data["license_id"]),
        tenant_id=UUID(data["tenant_id"]),
        sequence=data["sequence"],
        issued_at=data["issued_at"],
        not_before=data["not_before"],
        expires_at=data["expires_at"],
        modules=modules,
        features=features,
        device_capacity=data["device_capacity"],
        collector_capacity=data["collector_capacity"],
    )
