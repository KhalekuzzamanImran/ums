from api.permissions import HasActionPermission, HasTenantContext
from apps.devices.models import Device
from rest_framework.permissions import IsAuthenticated
from rest_framework.viewsets import ModelViewSet

from .serializers import DeviceReadSerializer, DeviceWriteSerializer


class DeviceViewSet(ModelViewSet):
    permission_classes = [IsAuthenticated, HasTenantContext, HasActionPermission]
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
        if self.request.site_context:
            return qs.filter(site=self.request.site_context)
        if self.request.membership_queryset.filter(site__isnull=True).exists():
            return qs
        return qs.filter(
            site_id__in=self.request.membership_queryset.exclude(site__isnull=True).values(
                "site_id"
            )
        )

    def get_serializer_class(self):
        return (
            DeviceWriteSerializer
            if self.action in {"create", "update", "partial_update"}
            else DeviceReadSerializer
        )
