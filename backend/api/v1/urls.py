from api.v1.catalog.views import (
    DeviceModelViewSet,
    DeviceTypeViewSet,
    ManufacturerViewSet,
    ProtocolCapabilityViewSet,
    UnitViewSet,
    UtilityViewSet,
)
from api.v1.devices.views import DeviceViewSet
from api.v1.organizations.views import (
    LocationViewSet,
    OrganizationUnitViewSet,
    OrganizationViewSet,
    SiteViewSet,
)
from django.urls import include, path
from rest_framework.routers import DefaultRouter

router = DefaultRouter()
router.register("organizations", OrganizationViewSet, basename="organization")
router.register("organization-units", OrganizationUnitViewSet, basename="organization-unit")
router.register("sites", SiteViewSet, basename="site")
router.register("locations", LocationViewSet, basename="location")
router.register("devices", DeviceViewSet, basename="device")
router.register("catalog/utilities", UtilityViewSet, basename="utility")
router.register("catalog/units", UnitViewSet, basename="unit")
router.register("catalog/manufacturers", ManufacturerViewSet, basename="manufacturer")
router.register("catalog/device-types", DeviceTypeViewSet, basename="device-type")
router.register("catalog/device-models", DeviceModelViewSet, basename="device-model")
router.register(
    "catalog/protocol-capabilities", ProtocolCapabilityViewSet, basename="protocol-capability"
)

urlpatterns = [path("auth/", include("api.v1.auth.urls")), path("", include(router.urls))]
