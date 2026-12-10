"""Persist and verify the monotonic tenant/installation trust history."""

import base64
import json

from apps.audit.services.writer import AuditWriter
from apps.licensing.models import Installation, InstalledLicense, LicenseTrustSnapshot
from apps.licensing.trust import assert_continuity, trust_document
from apps.licensing.verification import verification_keys
from apps.tenancy.models import Tenant
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone


def current_trust(tenant, installation):
    return LicenseTrustSnapshot.objects.filter(tenant=tenant, installation=installation).first()


def verified_snapshot(record):
    envelope = {
        "version": 1,
        "payload": base64.b64encode(record.payload).decode(),
        "signature": base64.b64encode(record.signature).decode(),
    }
    document, _, _ = trust_document(
        json.dumps(envelope).encode(),
        roots=verification_keys(settings.LICENSE_TRUST_ROOT_KEYS),
        installation_id=record.installation.public_id,
        tenant_id=record.tenant.public_id,
        now=int(timezone.now().timestamp()),
    )
    if document["sequence"] != record.sequence:
        raise ValueError("Stored licensing trust sequence does not match the signed document.")
    return document


@transaction.atomic
def import_trust(raw, *, actor, tenant_id):
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied
    installation = Installation.objects.select_for_update().get(singleton=1)
    tenant = Tenant.objects.get(public_id=tenant_id)
    document, payload, signature = trust_document(
        raw,
        roots=verification_keys(settings.LICENSE_TRUST_ROOT_KEYS),
        installation_id=installation.public_id,
        tenant_id=tenant.public_id,
        now=int(timezone.now().timestamp()),
    )
    current = current_trust(tenant, installation)
    sequence = document["sequence"]
    if current is not None:
        if (
            sequence == current.sequence
            and bytes(current.payload) == payload
            and bytes(current.signature) == signature
        ):
            return current
        if sequence <= current.sequence:
            raise ValueError("The licensing trust sequence would replay or roll back.")
        assert_continuity(verified_snapshot(current), document)
    installed = InstalledLicense.objects.filter(tenant=tenant, installation=installation).first()
    if installed is not None:
        record = document["license_status"].get(str(installed.vendor_license_id))
        if record and record["license_sequence"] != installed.sequence:
            raise ValueError("Trust record does not match the installed license sequence.")
    saved = LicenseTrustSnapshot.objects.create(
        tenant=tenant,
        installation=installation,
        sequence=sequence,
        payload=payload,
        signature=signature,
    )
    AuditWriter.write(
        category="LICENSING",
        action="TRUST_IMPORT",
        actor_user=actor,
        object_type="LicenseTrustSnapshot",
        object_id=str(saved.public_id),
        metadata={"tenant_id": str(tenant.public_id), "sequence": sequence},
    )
    return saved
