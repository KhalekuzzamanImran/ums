from collections.abc import Mapping
from uuid import UUID

from apps.audit.services.writer import AuditWriter
from apps.organizations.models import Organization
from apps.tenancy.models import Tenant, TenantMembership, TenantStatus
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

UNCHANGED = object()


@transaction.atomic
def set_membership(*, tenant_id, user_id, status, actor, valid_from=UNCHANGED, valid_to=UNCHANGED):
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied("Platform administrator required.")
    tenant = Tenant.objects.select_for_update().get(public_id=tenant_id)
    member = TenantMembership.objects.filter(tenant=tenant, user_id=user_id).first()
    member = member or TenantMembership(tenant=tenant, user_id=user_id)
    old_status = member.status if member.pk else None
    member.status = status
    if valid_from is not UNCHANGED:
        member.valid_from = valid_from
    if valid_to is not UNCHANGED:
        member.valid_to = valid_to
    member.full_clean()
    member.save()
    AuditWriter.write(
        category="TENANCY",
        action="SET_MEMBERSHIP",
        actor_user=actor,
        object_type="TenantMembership",
        object_id=str(member.public_id),
        changes={"status": {"before": old_status, "after": status}},
        metadata={
            "tenant_id": str(tenant.public_id),
            "valid_from": member.valid_from.isoformat() if member.valid_from else None,
            "valid_to": member.valid_to.isoformat() if member.valid_to else None,
        },
    )
    return member


def parse_mapping(rows):
    if not isinstance(rows, list):
        raise ValidationError("Expected a JSON array of mapping objects.")
    result = {}
    for row in rows:
        if not isinstance(row, Mapping) or set(row) != {"organization_id", "tenant_id"}:
            raise ValidationError("Each row requires organization_id and tenant_id.")
        try:
            organization_id = UUID(str(row["organization_id"]))
            tenant_id = UUID(str(row["tenant_id"]))
        except ValueError as exc:
            raise ValidationError("Mapping identifiers must be UUIDs.") from exc
        if organization_id in result:
            raise ValidationError(f"Duplicate organization: {organization_id}")
        result[organization_id] = tenant_id
    return result


@transaction.atomic
def map_organizations(rows, *, apply=False, actor=None):
    if apply and not (actor and actor.is_active and actor.is_superuser):
        raise PermissionDenied("Platform administrator required.")
    mapping = parse_mapping(rows)
    tenants = Tenant.objects.filter(public_id__in=set(mapping.values())).order_by("pk")
    organizations = Organization.objects.order_by("pk")
    if apply:
        tenants = tenants.select_for_update()
        organizations = organizations.select_for_update()
    tenants = {tenant.public_id: tenant for tenant in tenants}
    organizations = {org.public_id: org for org in organizations}
    if unknown := mapping.keys() - organizations.keys():
        raise ValidationError(f"Unknown organizations: {', '.join(sorted(map(str, unknown)))}")
    if (
        missing := {org.public_id for org in organizations.values() if org.tenant_id is None}
        - mapping.keys()
    ):
        raise ValidationError(f"Unmapped organizations: {', '.join(sorted(map(str, missing)))}")

    changes = []
    for organization_id, tenant_id in mapping.items():
        org = organizations[organization_id]
        tenant = tenants.get(tenant_id)
        if tenant is None or tenant.status != TenantStatus.ACTIVE:
            raise ValidationError(f"Unknown or inactive tenant: {tenant_id}")
        if org.tenant_id == tenant.pk:
            continue
        if org.tenant_id is not None:
            raise ValidationError(f"Reassignment forbidden for organization: {organization_id}")
        changes.append((org, tenant))

    if apply:
        for org, tenant in changes:
            org.tenant = tenant
            org.save(update_fields=["tenant", "updated_at"])
            AuditWriter.write(
                category="TENANCY",
                action="MAP_ORGANIZATION",
                actor_user=actor,
                organization=org,
                object_type="Organization",
                object_id=str(org.public_id),
                metadata={"tenant_id": str(tenant.public_id)},
            )
    return [(str(org.public_id), str(tenant.public_id)) for org, tenant in changes]
