from api.permissions import HasActionPermission, HasOrganizationContext
from apps.devices.models import Device
from django.db.models import F, Q
from rest_framework.permissions import IsAuthenticated
from rest_framework.viewsets import ModelViewSet

from .serializers import DeviceReadSerializer, DeviceWriteSerializer


class DeviceViewSet(ModelViewSet):
    queryset = Device.objects.none()
    supports_location = True
    permission_classes = [IsAuthenticated, HasOrganizationContext, HasActionPermission]
    lookup_field = "public_id"
    search_fields = ("code", "name", "hostname", "serial_number", "asset_tag")
    ordering_fields = ("code", "name", "status", "installed_at", "last_seen_at", "created_at")
    filterset_fields = (
        "status",
        "is_active",
        "site__public_id",
        "location__public_id",
        "device_model__device_type__public_id",
        "device_model__manufacturer__public_id",
    )
    required_permissions = {
        "list": "devices.view_device",
        "retrieve": "devices.view_device",
        "create": "devices.add_device",
        "update": "devices.change_device",
        "partial_update": "devices.change_device",
        "destroy": "devices.delete_device",
    }

    def get_queryset(self):
        qs = Device.objects.filter(organization=self.request.organization).select_related(
            "site",
            "location",
            "device_model",
            "device_model__manufacturer",
            "device_model__device_type",
        )
        qs = qs.filter(site__organization=self.request.organization).filter(
            Q(location__isnull=True) | Q(location__site_id=F("site_id"))
        )
        if self.request.location_context:
            qs = qs.filter(location=self.request.location_context)
        if self.request.site_context:
            qs = qs.filter(site=self.request.site_context)
        scope = self.request.resource_scope
        return qs if scope.organization_wide else qs.filter(scope.locations_filter("location_id"))

    def get_serializer_class(self):
        return (
            DeviceWriteSerializer
            if self.action in {"create", "update", "partial_update"}
            else DeviceReadSerializer
        )
