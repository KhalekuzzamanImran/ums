from dataclasses import dataclass

from apps.capabilities.models import ProductFeature, ProductModule
from apps.capabilities.services import tenant_capabilities
from apps.licensing.entitlements import evaluate_license
from apps.organizations.services.access import PermissionService, ResourceScope
from apps.tenancy.models import TenantMembership
from django.utils import timezone

BMS_EDGE = "bms.edge"
BMS_TELEMETRY = "bms.telemetry"
# Independent collection entitlements per industrial protocol. Each one licenses collection
# only: device and collector capacity, resource grants and user permissions still apply.
EDGE_MODBUS = "edge.modbus"
EDGE_SNMP = "edge.snmp"
EDGE_SNMP_EVENTS = "edge.snmp.events"
EDGE_MQTT = "edge.mqtt"
PROTOCOL_FEATURES = {
    "BACNET_IP": BMS_EDGE,
    "MODBUS_TCP": EDGE_MODBUS,
    "MODBUS_RTU": EDGE_MODBUS,
    "MODBUS_RTU_TCP": EDGE_MODBUS,
    "SNMP": EDGE_SNMP,
    "SNMP_TRAP": EDGE_SNMP_EVENTS,
    "MQTT": EDGE_MQTT,
}
EDGE_FEATURES = frozenset(PROTOCOL_FEATURES.values())


@dataclass(frozen=True)
class EffectiveCapabilities:
    modules: frozenset[str]
    features: dict[str, tuple[str, ...]]
    device_capacity: int = 0
    collector_capacity: int = 0


def _prune(graph, selected):
    remaining = set()
    pending = graph.keys() & selected
    while pending:
        ready = {code for code in pending if set(graph[code]) <= remaining}
        if not ready:
            break
        remaining.update(ready)
        pending -= ready
    return frozenset(remaining)


# Local license states whose verified document still yields features (LIC-A04 continuity):
# VALID and GRACE for every caller, EXPIRED only for read-only history and dashboards.
_FEATURE_STATES = {"VALID", "GRACE"}


def effective_capabilities(tenant, *, read_only=False):
    evaluation = evaluate_license(tenant)
    if evaluation.license is None or not (
        evaluation.status in _FEATURE_STATES or (read_only and evaluation.status == "EXPIRED")
    ):
        return EffectiveCapabilities(frozenset(), {})
    license = evaluation.license
    selected_modules, selected_features = tenant_capabilities(tenant)
    modules = _prune(
        dict(ProductModule.objects.filter(is_active=True).values_list("code", "dependencies")),
        selected_modules & license.modules,
    )
    candidates = {
        feature.code: feature
        for feature in ProductFeature.objects.filter(is_active=True, module__code__in=modules)
    }
    allowed = _prune(
        {code: feature.dependencies for code, feature in candidates.items()},
        selected_features & license.features,
    )
    return EffectiveCapabilities(
        modules,
        {code: tuple(candidates[code].permissions) for code in allowed},
        license.device_capacity,
        license.collector_capacity,
    )


def feature_allows_device(user, organization, device, feature, permission):
    if (
        not user.is_authenticated
        or not user.is_active
        or not organization.is_active
        or not organization.tenant_id
        or device.organization_id != organization.pk
        or device.site.organization_id != organization.pk
        or (device.location_id and device.location.site_id != device.site_id)
    ):
        return False
    if (
        not TenantMembership.objects.current(timezone.now())
        .filter(tenant_id=organization.tenant_id, user=user)
        .exists()
    ):
        return False
    read_only = permission.partition(".")[2].startswith("view_")
    bindings = effective_capabilities(organization.tenant, read_only=read_only).features.get(
        feature
    )
    if bindings is None:
        return False
    for required in {permission, *bindings}:
        scope = ResourceScope.from_grants(
            PermissionService.grants(user, organization, required, site=device.site),
            organization,
        )
        if not scope.permits(site=device.site_id, location=device.location_id):
            return False
    return True
