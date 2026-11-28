from api.permissions import HasActionPermission, HasTenantContext
from apps.organizations.models import Location, Organization, OrganizationUnit, Site
from rest_framework.permissions import IsAuthenticated
from rest_framework.viewsets import ModelViewSet, ReadOnlyModelViewSet

from .serializers import (
    LocationSerializer,
    OrganizationSerializer,
    OrganizationUnitSerializer,
    SiteSerializer,
)


class OrganizationViewSet(ReadOnlyModelViewSet):
    serializer_class = OrganizationSerializer
    permission_classes = [IsAuthenticated]
    lookup_field = "public_id"

    def get_queryset(self):
        return (
            Organization.objects.filter(
                memberships__user=self.request.user, memberships__is_active=True, is_active=True
            )
            .distinct()
            .order_by("name")
        )


class BaseTenantViewSet(ModelViewSet):
    permission_classes = [IsAuthenticated, HasTenantContext, HasActionPermission]
    lookup_field = "public_id"
    required_permissions = {}


class OrganizationUnitViewSet(BaseTenantViewSet):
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
        return OrganizationUnit.objects.filter(
            organization=self.request.organization
        ).select_related("parent_unit")

    def perform_create(self, serializer):
        serializer.save(organization=self.request.organization)


class SiteViewSet(BaseTenantViewSet):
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

    def get_queryset(self):
        qs = Site.objects.filter(organization=self.request.organization).select_related("concern")
        site = self.request.site_context
        if site:
            qs = qs.filter(id=site.id)
        elif not self.request.membership_queryset.filter(site__isnull=True).exists():
            qs = qs.filter(
                id__in=self.request.membership_queryset.exclude(site__isnull=True).values("site_id")
            )
        return qs


class LocationViewSet(BaseTenantViewSet):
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
        qs = Location.objects.filter(site__organization=self.request.organization).select_related(
            "site", "parent_location"
        )
        if self.request.site_context:
            return qs.filter(site=self.request.site_context)
        if self.request.membership_queryset.filter(site__isnull=True).exists():
            return qs
        return qs.filter(
            site_id__in=self.request.membership_queryset.exclude(site__isnull=True).values(
                "site_id"
            )
        )
