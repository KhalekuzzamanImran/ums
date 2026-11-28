from apps.organizations.models import Organization, OrganizationMembership, Site
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError


def resolve_tenant(request):
    org_id = request.headers.get("X-Organization-ID")
    if not org_id:
        raise ValidationError({"organization": "X-Organization-ID header is required."})
    organization = Organization.objects.filter(public_id=org_id, is_active=True).first()
    if organization is None:
        raise PermissionDenied("Organization is not accessible.")
    site_id = request.headers.get("X-Site-ID")
    site = None
    if site_id:
        site = Site.objects.filter(
            public_id=site_id, organization=organization, is_active=True
        ).first()
        if site is None:
            raise PermissionDenied("Site is not accessible.")
    now = timezone.now()
    memberships = OrganizationMembership.objects.filter(
        user=request.user, organization=organization, is_active=True
    ).filter(
        Q(valid_from__isnull=True) | Q(valid_from__lte=now),
        Q(valid_to__isnull=True) | Q(valid_to__gt=now),
    )
    if site is None:
        if not memberships.exists():
            raise PermissionDenied("Organization is not accessible.")
    elif not memberships.filter(Q(site__isnull=True) | Q(site=site)).exists():
        raise PermissionDenied("Site is not accessible.")
    request.organization = organization
    request.site_context = site
    request.membership_queryset = memberships
    return organization, site
