from apps.catalog.models import DeviceModel, DeviceType, Manufacturer, Unit, Utility
from apps.protocols.models import ProtocolCapability
from rest_framework.permissions import IsAuthenticated
from rest_framework.viewsets import ReadOnlyModelViewSet

from .serializers import (
    V1_PROTOCOL_CHOICES,
    DeviceModelSerializer,
    DeviceTypeSerializer,
    ManufacturerSerializer,
    ProtocolCapabilitySerializer,
    UnitSerializer,
    UtilitySerializer,
)


class BaseCatalogViewSet(ReadOnlyModelViewSet):
    permission_classes = [IsAuthenticated]
    lookup_field = "public_id"
    search_fields = ("code", "name")


class UtilityViewSet(BaseCatalogViewSet):
    serializer_class = UtilitySerializer
    queryset = Utility.objects.filter(is_active=True).order_by("name")


class UnitViewSet(BaseCatalogViewSet):
    serializer_class = UnitSerializer
    queryset = Unit.objects.filter(is_active=True).order_by("name")


class ManufacturerViewSet(BaseCatalogViewSet):
    serializer_class = ManufacturerSerializer
    queryset = Manufacturer.objects.filter(is_active=True).order_by("name")


class DeviceTypeViewSet(BaseCatalogViewSet):
    serializer_class = DeviceTypeSerializer
    queryset = DeviceType.objects.filter(is_active=True).order_by("name")


class DeviceModelViewSet(BaseCatalogViewSet):
    serializer_class = DeviceModelSerializer
    queryset = (
        DeviceModel.objects.filter(is_active=True)
        .select_related("manufacturer", "device_type")
        .order_by("manufacturer__name", "model_number")
    )


class ProtocolCapabilityViewSet(BaseCatalogViewSet):
    serializer_class = ProtocolCapabilitySerializer
    queryset = ProtocolCapability.objects.filter(
        is_active=True, protocol__in=[code for code, _ in V1_PROTOCOL_CHOICES]
    ).select_related("device_model")
    search_fields = ()
