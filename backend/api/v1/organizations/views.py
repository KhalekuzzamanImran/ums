from api.organization_scope import resolve_tenant
from api.permissions import HasActionPermission, HasOrganizationContext
from apps.organizations.models import (
    Location,
    Organization,
    OrganizationMembership,
    OrganizationUnit,
    Site,
)
from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.viewsets import ModelViewSet, ReadOnlyModelViewSet

from .serializers import (
    LocationSerializer,
    OrganizationSerializer,
    OrganizationUnitSerializer,
    SiteSerializer,
)


class OrganizationViewSet(ReadOnlyModelViewSet):
    queryset = Organization.objects.none()
    serializer_class = OrganizationSerializer
    permission_classes = [IsAuthenticated]
    lookup_field = "public_id"

    def get_queryset(self):
        tenant = resolve_tenant(self.request)
        now = timezone.now()
        memberships = OrganizationMembership.objects.filter(
            Q(valid_from__isnull=True) | Q(valid_from__lte=now),
            Q(valid_to__isnull=True) | Q(valid_to__gt=now),
            Q(role__organization_id=OuterRef("pk")) | Q(role__organization__isnull=True),
            Q(site__isnull=True) | Q(site__organization_id=OuterRef("pk"), site__is_active=True),
            organization_id=OuterRef("pk"),
            user=self.request.user,
            is_active=True,
            role__is_active=True,
        )
        tenant_grants = OrganizationMembership.objects.filter(
            Q(valid_from__isnull=True) | Q(valid_from__lte=now),
            Q(valid_to__isnull=True) | Q(valid_to__gt=now),
            tenant=tenant,
            organization__isnull=True,
            user=self.request.user,
            is_active=True,
            role__is_active=True,
            role__organization__isnull=True,
            role__is_system=True,
        )
        return Organization.objects.filter(
            Exists(memberships) | Exists(tenant_grants), tenant=tenant, is_active=True
        )


class BaseTenantViewSet(ModelViewSet):
    permission_classes = [IsAuthenticated, HasOrganizationContext, HasActionPermission]
    lookup_field = "public_id"
    required_permissions = {}


class OrganizationUnitViewSet(BaseTenantViewSet):
    queryset = OrganizationUnit.objects.none()
    serializer_class = OrganizationUnitSerializer
    search_fields = ("code", "name")
    filterset_fields = ("type", "is_active")
    required_permissions = {
        "list": "organizations.view_organizationunit",
        "retrieve": "organizations.view_organizationunit",
        "create": "organizations.add_organizationunit",
        "update": "organizations.change_organizationunit",
        "partial_update": "organizations.change_organizationunit",
        "destroy": "organizations.delete_organizationunit",
    }

    def get_queryset(self):
        qs = OrganizationUnit.objects.filter(
            Q(parent_unit__isnull=True) | Q(parent_unit__organization_id=F("organization_id")),
            organization=self.request.organization,
        ).select_related("parent_unit")

        scope = self.request.resource_scope
        if self.request.site_context:
            return qs.none()
        return qs if scope.organization_wide else qs.filter(pk__in=scope.units)

    def perform_create(self, serializer):
        serializer.save(organization=self.request.organization)


class SiteViewSet(BaseTenantViewSet):
    queryset = Site.objects.none()
    serializer_class = SiteSerializer
    search_fields = ("code", "name")
    filterset_fields = ("is_active",)
    required_permissions = {
        "list": "organizations.view_site",
        "retrieve": "organizations.view_site",
        "create": "organizations.add_site",
        "update": "organizations.change_site",
        "partial_update": "organizations.change_site",
        "destroy": "organizations.delete_site",
    }

    def perform_create(self, serializer):
        serializer.save(organization=self.request.organization)

    def get_queryset(self):
        qs = Site.objects.filter(
            organization=self.request.organization, concern__organization_id=F("organization_id")
        ).select_related("concern")
        site = self.request.site_context
        if site:
            qs = qs.filter(id=site.id)
        scope = self.request.resource_scope
        return qs if scope.organization_wide else qs.filter(pk__in=scope.sites)


class LocationViewSet(BaseTenantViewSet):
    queryset = Location.objects.none()
    supports_location = True
    serializer_class = LocationSerializer
    search_fields = ("code", "name")
    filterset_fields = ("site__public_id", "is_active")
    required_permissions = {
        "list": "organizations.view_location",
        "retrieve": "organizations.view_location",
        "create": "organizations.add_location",
        "update": "organizations.change_location",
        "partial_update": "organizations.change_location",
        "destroy": "organizations.delete_location",
    }

    def get_queryset(self):
        qs = Location.objects.filter(
            Q(parent_location__isnull=True) | Q(parent_location__site_id=F("site_id")),
            site__organization=self.request.organization,
        ).select_related("site", "parent_location")
        if self.request.location_context:
            qs = qs.filter(pk=self.request.location_context.pk)
        if self.request.site_context:
            qs = qs.filter(site=self.request.site_context)
        scope = self.request.resource_scope
        return qs if scope.organization_wide else qs.filter(scope.locations_filter("pk"))
