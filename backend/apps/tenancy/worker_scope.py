from apps.tenancy.models import TenantStatus
from django.db.models import F, Q


class WorkerScopeError(ValueError):
    """Work item does not match its declared tenant or resource relationships."""


def scoped_organizations(prefix):
    return Q(**{f"{prefix}__tenant__status": TenantStatus.ACTIVE, f"{prefix}__is_active": True})


def device_relationships(prefix):
    return (
        Q(**{f"{prefix}__site__organization_id": F(f"{prefix}__organization_id")})
        & (
            Q(**{f"{prefix}__location__isnull": True})
            | Q(**{f"{prefix}__location__site_id": F(f"{prefix}__site_id")})
        )
        & Q(**{f"{prefix}__is_active": True, f"{prefix}__site__is_active": True})
    )


def endpoint_relationships(prefix):
    device = f"{prefix}__device"
    return (
        device_relationships(device)
        & Q(**{f"{prefix}__is_active": True})
        & (
            Q(**{f"{prefix}__gateway__isnull": True})
            | Q(
                **{
                    f"{prefix}__gateway__site_id": F(f"{device}__site_id"),
                    f"{prefix}__gateway__organization_id": F(f"{device}__organization_id"),
                    f"{prefix}__gateway__is_active": True,
                }
            )
        )
        & (
            Q(**{f"{prefix}__credential__isnull": True})
            | Q(
                **{
                    f"{prefix}__credential__organization_id": F(f"{device}__organization_id"),
                    f"{prefix}__credential__is_active": True,
                }
            )
        )
    )
