from apps.audit.services.writer import AuditWriter
from apps.licensing.models import Installation, InstalledLicense
from apps.licensing.trust import is_revoked, snapshot_keys
from apps.licensing.trust_store import current_trust, verified_snapshot
from apps.licensing.verification import verify_license
from apps.tenancy.models import Tenant
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone


@transaction.atomic
def import_license(payload, signature, *, actor, tenant_id, trusted_keys):
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied
    installation = Installation.objects.select_for_update().get(singleton=1)
    tenant = Tenant.objects.get(public_id=tenant_id)
    trust = current_trust(tenant, installation)
    document = verified_snapshot(trust) if trust else None
    verified = verify_license(
        payload,
        signature,
        trusted_keys=snapshot_keys(document) if document else trusted_keys,
        installation_id=installation.public_id,
    )
    if verified.tenant_id != tenant.public_id:
        raise ValueError("License belongs to another tenant.")
    if document and is_revoked(document, verified.license_id, verified.sequence):
        raise ValueError("The signed license has been revoked.")
    if not verified.not_before <= int(timezone.now().timestamp()) < verified.expires_at:
        raise ValueError("License is outside its activation window.")
    saved = InstalledLicense.objects.filter(tenant=tenant).first()
    if saved is not None and saved.sequence >= verified.sequence:
        if bytes(saved.payload) == payload and bytes(saved.signature) == signature:
            return saved
        raise ValueError("License sequence would replay or replace a newer license.")
    saved, _ = InstalledLicense.objects.update_or_create(
        tenant=tenant,
        defaults={
            "installation": installation,
            "vendor_license_id": verified.license_id,
            "sequence": verified.sequence,
            "payload": payload,
            "signature": signature,
        },
    )
    AuditWriter.write(
        category="LICENSING",
        action="IMPORT",
        actor_user=actor,
        object_type="InstalledLicense",
        object_id=str(saved.public_id),
        metadata={"tenant_id": str(tenant.public_id), "sequence": verified.sequence},
    )
    return saved
