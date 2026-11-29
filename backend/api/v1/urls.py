from api.v1.catalog.views import (
    DeviceModelViewSet,
    DeviceTypeViewSet,
    ManufacturerViewSet,
    ProtocolCapabilityViewSet,
    UnitViewSet,
    UtilityViewSet,
)
from api.v1.devices.views import DeviceViewSet
from api.v1.equipment import EquipmentDetailView, EquipmentRolesView
from api.v1.equipment_analytics import (
    EquipmentEfficiencyView,
    EquipmentIntensityView,
    EquipmentPeriodView,
    EquipmentRuntimeView,
)
from api.v1.licensing import LicenseStatusView
from api.v1.organizations.views import (
    LocationViewSet,
    OrganizationUnitViewSet,
    OrganizationViewSet,
    SiteViewSet,
)
from api.v1.platform_configuration import CapabilityConfigurationView
from api.v1.utility_analytics import (
    UtilityIntervalDemandView,
    UtilityPeakDemandView,
    UtilityPeriodView,
    UtilityProductionTrendView,
    UtilityProductionView,
    UtilityTrendView,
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

urlpatterns = [
    path("auth/", include("api.v1.auth.urls")),
    path(
        "capabilities/tenants/<uuid:tenant_id>/",
        CapabilityConfigurationView.as_view(),
        name="tenant-capabilities",
    ),
    path(
        "licenses/tenants/<uuid:tenant_id>/status/",
        LicenseStatusView.as_view(),
        name="license-status",
    ),
    path("", include("api.v1.bms")),
    path("", include("api.v1.workspace")),
    path("", include("api.v1.utility_rollups")),
    path("", include("api.v1.reports")),
    path(
        "analytics/devices/<uuid:device_id>/consumption/",
        UtilityPeriodView.as_view(),
        name="utility-consumption",
    ),
    path(
        "analytics/devices/<uuid:device_id>/peak-demand/",
        UtilityPeakDemandView.as_view(),
        name="utility-peak-demand",
    ),
    path(
        "analytics/devices/<uuid:device_id>/interval-demand/",
        UtilityIntervalDemandView.as_view(),
        name="utility-interval-demand",
    ),
    path(
        "analytics/devices/<uuid:device_id>/production/",
        UtilityProductionView.as_view(),
        name="utility-production",
    ),
    path(
        "equipment/assets/<uuid:asset_id>/", EquipmentDetailView.as_view(), name="equipment-detail"
    ),
    path(
        "equipment/assets/<uuid:asset_id>/roles/",
        EquipmentRolesView.as_view(),
        name="equipment-roles",
    ),
    path(
        "analytics/devices/<uuid:device_id>/consumption-trend/",
        UtilityTrendView.as_view(),
        name="utility-consumption-trend",
    ),
    path(
        "analytics/devices/<uuid:device_id>/production-trend/",
        UtilityProductionTrendView.as_view(),
        name="utility-production-trend",
    ),
    path(
        "equipment/assets/<uuid:asset_id>/analytics/period/",
        EquipmentPeriodView.as_view(),
        name="equipment-period",
    ),
    path(
        "equipment/assets/<uuid:asset_id>/analytics/intensity/",
        EquipmentIntensityView.as_view(),
        name="equipment-intensity",
    ),
    path(
        "equipment/assets/<uuid:asset_id>/analytics/runtime/",
        EquipmentRuntimeView.as_view(),
        name="equipment-runtime",
    ),
    path(
        "equipment/assets/<uuid:asset_id>/analytics/energy-efficiency/",
        EquipmentEfficiencyView.as_view(),
        name="equipment-energy-efficiency",
    ),
    path("", include(router.urls)),
]
