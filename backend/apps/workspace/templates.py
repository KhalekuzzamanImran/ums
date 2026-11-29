from uuid import UUID

from apps.business.services.equipment_analytics import resolve_role_bindings
from apps.business.services.utility_analytics import READ_NUMERIC_HISTORY
from apps.capabilities.effective import BMS_TELEMETRY
from apps.configuration.models import EquipmentAsset
from apps.metrics.models import MetricValueType
from apps.workspace.services import UTILITY_WIDGETS, WIDGETS, validate_definition
from django.core.exceptions import PermissionDenied

# Roles in this template describe measurement bindings, independent of controller addresses.
MEASUREMENTS = {
    "temperature": ("Temperature", "numeric"),
    "humidity": ("Relative humidity", "numeric"),
    "co2": ("CO₂ concentration", "numeric"),
    "fan": ("Fan status", "status"),
    "filter_alarm": ("Filter alarm", "status"),
    "setpoint": ("Setpoint", "numeric"),
    "equipment": ("Equipment status", "status"),
}


def environmental_workspace(device_id: UUID, bindings):
    if not isinstance(bindings, dict) or not bindings or bindings.keys() - MEASUREMENTS.keys():
        raise ValueError("Provide at least one supported environmental measurement binding.")
    widgets = []
    for code, (label, kind) in MEASUREMENTS.items():
        if code not in bindings:
            continue
        if not isinstance(bindings[code], str) or str(UUID(bindings[code])) != bindings[code]:
            raise ValueError("Measurement bindings must be canonical metric UUIDs.")
        index = len(widgets)
        widgets.append(
            {
                "code": code,
                "label": label,
                "kind": kind,
                "device": str(device_id),
                "metric": bindings[code],
                "x": 4 * (index % 3),
                "y": 2 * (index // 3),
                "width": 4,
                "height": 2,
            }
        )
    trend_y = 2 * ((len(widgets) + 2) // 3)
    for index, code in enumerate(
        code for code in ("temperature", "humidity", "co2") if code in bindings
    ):
        widgets.append(
            {
                "code": f"{code}.trend",
                "label": f"{MEASUREMENTS[code][0]} trend",
                "kind": "line",
                "device": str(device_id),
                "metric": bindings[code],
                "x": 0,
                "y": trend_y + 3 * index,
                "width": 12,
                "height": 3,
            }
        )
    permission = (
        "telemetry.view_latestnumerictelemetry"
        if any(widget["kind"] == "numeric" for widget in widgets)
        else "telemetry.view_lateststatetelemetry"
    )
    definition = {
        "navigation": [
            {
                "code": "environment",
                "label": "Environmental monitoring",
                "icon": "chart",
                "route": "dashboard",
                "feature": BMS_TELEMETRY,
                "permission": permission,
                "children": [],
                "order": 100,
            }
        ],
        "dashboards": [
            {"code": "environment", "label": "Environmental monitoring", "widgets": widgets}
        ],
    }
    validate_definition(definition)
    return definition


def utility_workspace(document):
    if (
        not isinstance(document, dict)
        or document.keys() != {"label", "measurements"}
        or not isinstance(document["measurements"], list)
        or not 1 <= len(document["measurements"]) <= 30
    ):
        raise ValueError("Provide a label and between 1 and 30 utility measurement bindings.")
    widgets = []
    for index, binding in enumerate(document["measurements"]):
        if (
            not isinstance(binding, dict)
            or binding.keys() != {"code", "label", "kind", "device", "metric"}
            or not isinstance(binding["kind"], str)
            or binding["kind"] not in UTILITY_WIDGETS
        ):
            raise ValueError("Provide consumption, production or peak_demand widget bindings.")
        widgets.append(
            {**binding, "x": 4 * (index % 3), "y": 2 * (index // 3), "width": 4, "height": 2}
        )
    navigation = [
        {
            "code": UTILITY_WIDGETS[kind],
            "label": label,
            "icon": "utility",
            "route": "utility_overview",
            "feature": UTILITY_WIDGETS[kind],
            "permission": READ_NUMERIC_HISTORY,
            "children": [],
            "order": 100 + index,
        }
        for index, (kind, label) in enumerate(
            (
                ("consumption", "Utility consumption"),
                ("peak_demand", "Peak demand"),
                ("production", "Utility production"),
            )
        )
        if any(widget["kind"] == kind for widget in widgets)
    ]
    definition = {
        "navigation": navigation,
        "dashboards": [{"code": "utility", "label": document["label"], "widgets": widgets}],
    }
    validate_definition(definition)
    return definition


EQUIPMENT_DASHBOARD_ROUTES = {
    "equipment": "industrial_monitoring",
    "utility": "utility",
    "utility_system": "utility_system",
    "executive": "executive_dashboard",
}


def equipment_workspace(organization_id, document, *, actor):
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied
    if (
        not isinstance(document, dict)
        or document.keys() != {"code", "label", "view", "widgets"}
        or not isinstance(document["view"], str)
        or document["view"] not in EQUIPMENT_DASHBOARD_ROUTES
        or not isinstance(document["widgets"], list)
        or not 1 <= len(document["widgets"]) <= 30
    ):
        raise ValueError("Provide a supported view and between 1 and 30 equipment widgets.")
    widgets, grants = [], set()
    for index, entry in enumerate(document["widgets"]):
        if (
            not isinstance(entry, dict)
            or entry.keys() != {"code", "label", "kind", "asset", "role"}
            or not isinstance(entry["kind"], str)
            or entry["kind"] not in WIDGETS.keys() | UTILITY_WIDGETS.keys()
            or not isinstance(entry["role"], str)
            or not 1 <= len(entry["role"]) <= 64
            or not isinstance(entry["asset"], str)
        ):
            raise ValueError("Each widget requires a registered kind and an equipment role.")
        asset = (
            EquipmentAsset.objects.filter(
                public_id=UUID(entry["asset"]),
                is_active=True,
                system__site__organization__public_id=organization_id,
                system__site__organization__tenant__status="ACTIVE",
                system__site__is_active=True,
                system__utility__is_active=True,
                system__is_active=True,
                device__is_active=True,
                template__is_active=True,
            )
            .select_related("system__site", "device", "template")
            .first()
        )
        if asset is None:
            raise ValueError("Equipment is outside the workspace scope.")
        try:
            asset.clean()
            binding = resolve_role_bindings(asset, [entry["role"]])[entry["role"]]
        except PermissionDenied as exc:
            raise ValueError("The equipment role is unavailable.") from exc
        state = binding.measurement.metric.value_type == MetricValueType.STATE
        kind = entry["kind"]
        if feature := UTILITY_WIDGETS.get(kind):
            grants.add((feature, READ_NUMERIC_HISTORY))
        else:
            if kind in {"numeric", "gauge", "kpi", "status"} and (kind == "status") != state:
                raise ValueError("A card must match the role's measurement type.")
            granularity = "latest" if WIDGETS[kind] == "latest" else ""
            datatype = "state" if state else "numeric"
            grants.add((BMS_TELEMETRY, f"telemetry.view_{granularity}{datatype}telemetry"))
        widgets.append(
            {
                "code": entry["code"],
                "label": entry["label"],
                "kind": kind,
                "device": str(binding.device.public_id),
                "metric": str(binding.measurement.public_id),
                "x": 4 * (index % 3),
                "y": 2 * (index // 3),
                "width": 4,
                "height": 2,
            }
        )
    definition = {
        "navigation": [
            {
                "code": f"{document['code']}.source{index}",
                "label": document["label"],
                "icon": "equipment",
                "route": EQUIPMENT_DASHBOARD_ROUTES[document["view"]],
                "feature": feature,
                "permission": permission,
                "children": [],
                "order": 100 + index,
            }
            for index, (feature, permission) in enumerate(sorted(grants))
        ],
        "dashboards": [{"code": document["code"], "label": document["label"], "widgets": widgets}],
    }
    validate_definition(definition)
    return definition
