from uuid import UUID

from apps.organizations.models import Location, Organization, Site
from apps.tenancy.models import TenantMembership
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError


def header_uuid(request, header, *, required=False):
    value = request.headers.get(header)
    if value is None and not required:
        return None
    try:
        return UUID(str(value))
    except ValueError as exc:
        raise ValidationError({header: "A valid UUID is required."}) from exc


def resolve_tenant(request):
    if not (request.user.is_authenticated and request.user.is_active):
        raise PermissionDenied("Tenant is not accessible.")
    tenant_id = header_uuid(request, "X-Tenant-ID", required=True)
    membership = (
        TenantMembership.objects.current(timezone.now())
        .select_related("tenant")
        .filter(user=request.user, tenant__public_id=tenant_id)
        .first()
    )
    if membership is None:
        raise PermissionDenied("Tenant is not accessible.")
    request.tenant = membership.tenant
    return membership.tenant


def resolve_organization_scope(request):
    tenant = resolve_tenant(request)
    org_id = header_uuid(request, "X-Organization-ID", required=True)
    organization = Organization.objects.filter(
        public_id=org_id, tenant=tenant, is_active=True
    ).first()
    if organization is None:
        raise PermissionDenied("Organization is not accessible.")
    site_id = header_uuid(request, "X-Site-ID")
    location_id = header_uuid(request, "X-Location-ID")
    site = location = None
    if site_id is not None:
        site = Site.objects.filter(
            public_id=site_id, organization=organization, is_active=True
        ).first()
        if site is None:
            raise PermissionDenied("Site is not accessible.")
    if location_id is not None:
        location = Location.objects.filter(public_id=location_id, site=site, is_active=True).first()
        if location is None:
            raise PermissionDenied("Location is not accessible.")
    request.organization = organization
    request.site_context = site
    request.location_context = location
    return organization, site
