import base64
import json
from uuid import UUID

from apps.licensing.entitlements import configured_verification_keys
from apps.licensing.models import Installation, InstalledLicense
from apps.licensing.services import import_license
from apps.tenancy.models import Tenant
from django.core.exceptions import PermissionDenied
from django.db import transaction

MAX_RESPONSE_BYTES = 90000


def activation_request(installation_id: UUID, tenant_id: UUID, last_sequence: int | None):
    return {
        "version": 1,
        "operation": "activate" if last_sequence is None else "renew",
        "installation_id": str(installation_id),
        "tenant_id": str(tenant_id),
        "last_sequence": last_sequence,
    }


def _unique_fields(pairs):
    document = {}
    for key, value in pairs:
        if key in document:
            raise ValueError("Duplicate activation response field.")
        document[key] = value
    return document


def parse_activation_response(raw: bytes):
    if not raw or len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("Activation response size is invalid.")
    try:
        envelope = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("Invalid activation response JSON.") from exc
    if (
        not isinstance(envelope, dict)
        or envelope.keys() != {"version", "payload", "signature"}
        or type(envelope["version"]) is not int
        or envelope["version"] != 1
        or not isinstance(envelope["payload"], str)
        or not isinstance(envelope["signature"], str)
    ):
        raise ValueError("Activation response contract mismatch.")
    payload = base64.b64decode(envelope["payload"], validate=True)
    signature = base64.b64decode(envelope["signature"], validate=True)
    if not 1 <= len(payload) <= 65536 or len(signature) != 64:
        raise ValueError("Invalid payload or signature size.")
    return payload, signature


def _require_platform_admin(actor):
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied


@transaction.atomic
def export_request(*, tenant_id, actor):
    _require_platform_admin(actor)
    tenant = Tenant.objects.get(public_id=tenant_id)
    installation, _ = Installation.objects.get_or_create(singleton=1)
    sequence = (
        InstalledLicense.objects.filter(tenant=tenant).values_list("sequence", flat=True).first()
    )
    return activation_request(installation.public_id, tenant.public_id, sequence)


def accept_response(raw, *, tenant_id, actor):
    _require_platform_admin(actor)
    payload, signature = parse_activation_response(raw)
    return import_license(
        payload,
        signature,
        actor=actor,
        tenant_id=tenant_id,
        trusted_keys=configured_verification_keys(),
    )
