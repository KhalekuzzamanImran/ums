"""Versioned reusable dashboard templates rendered into ordinary workspace revisions.

A template does not add a dashboard runtime. It constrains which already
registered widget kinds of the existing dashboard groups may be used, supplies
navigation and layout defaults, and validates customer bindings. Rendering
produces a normal workspace definition that the existing publication services
validate, version and serve.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from uuid import UUID

from apps.alerts.services.numeric_evaluation import ALERT_FEATURE
from apps.business.models import EmissionInventoryRevision, UtilityRollupRevision
from apps.business.services.emissions import FEATURE as EMISSIONS_FEATURE
from apps.business.services.indicators import FEATURE as INDICATOR_FEATURE
from apps.business.services.utility_analytics import (
    READ_NUMERIC_HISTORY,
    UTILITY_CONSUMPTION,
    UTILITY_PEAK_DEMAND,
    UTILITY_PRODUCTION,
)
from apps.business.services.utility_rollups import OPERATIONS as ROLLUP_OPERATIONS
from apps.capabilities.effective import BMS_TELEMETRY, effective_capabilities
from apps.catalog.models import Utility
from apps.configuration.models import EquipmentAsset, EquipmentMeasurementBinding, UtilitySystem
from apps.configuration.services.equipment import EQUIPMENT_FEATURE
from apps.configuration.services.equipment_catalog import UTILITIES
from apps.configuration.services.equipment_readiness import (
    BLOCKING_STATES,
    measurement_collection_state,
)
from apps.devices.models import Device
from apps.maintenance.services.orders import FEATURE as MAINTENANCE_FEATURE
from apps.metrics.models import DeviceModelMetric
from apps.notifications.services.routing import FEATURE as NOTIFICATION_FEATURE
from apps.organizations.models import Organization
from apps.workspace.equipment_analytics_dashboards import (
    COMPARISONS,
    RATIO_KINDS,
    TREND_KINDS,
)
from apps.workspace.equipment_analytics_dashboards import FIELDS as EQUIPMENT_FIELDS
from apps.workspace.equipment_analytics_dashboards import KINDS as EQUIPMENT_KINDS
from apps.workspace.models import WorkspaceRevision
from apps.workspace.operations_dashboards import ALERTS, ORDERS
from apps.workspace.services import (
    ICONS,
    SCOPES,
    _code,
    _label,
    save_workspace,
    validate_workspace,
)
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q

SCHEMA = "common_ums.workspace_templates.v1"
TEMPLATE_PREFIX = "template."
GROUP_PREFIX = "template_group."
MAX_INSTANCES = 8

GROUPS = {
    "device": "dashboards",
    "indicator": "indicator_dashboards",
    "analytics": "analytics_dashboards",
    "operations": "operations_dashboards",
    "equipment": "equipment_analytics_dashboards",
}
LATEST = frozenset({"kpi", "numeric", "status", "gauge"})
HISTORY = frozenset({"line", "bar", "area", "table"})
UTILITY_KINDS = frozenset({"consumption", "production", "peak_demand"})
ROLLUPS = frozenset({"rollup_total", "rollup_trend", "site_comparison", "utility_distribution"})
INBOX = frozenset({"unread_notifications"})
EQUIPMENT_PERIOD = frozenset({"runtime", "availability", "runtime_trend", "availability_trend"})
EQUIPMENT_STATUS = frozenset({"readiness", "freshness"})
EQUIPMENT_ALL = frozenset(EQUIPMENT_KINDS)
RATIO_WIDGETS = frozenset(RATIO_KINDS) | {"efficiency_comparison", "intensity_comparison"}
OPERATIONS_ALL = frozenset(ALERTS | ORDERS) | INBOX
WIDE_KINDS = (
    HISTORY
    | TREND_KINDS
    | {"rollup_trend", "emissions", "indicator", "alert_trend", "recent_alerts"}
    | {"site_comparison", "utility_distribution"}
    | COMPARISONS.keys()
)
KIND_FEATURES = {
    **dict.fromkeys(LATEST | HISTORY, BMS_TELEMETRY),
    "consumption": UTILITY_CONSUMPTION,
    "production": UTILITY_PRODUCTION,
    "peak_demand": UTILITY_PEAK_DEMAND,
    "indicator": INDICATOR_FEATURE,
    "emissions": EMISSIONS_FEATURE,
    **dict.fromkeys(ALERTS, ALERT_FEATURE),
    **dict.fromkeys(ORDERS, MAINTENANCE_FEATURE),
    "unread_notifications": NOTIFICATION_FEATURE,
    **dict.fromkeys(EQUIPMENT_ALL, EQUIPMENT_FEATURE),
}
NAVIGATION_PERMISSIONS = {
    BMS_TELEMETRY: "telemetry.view_latestnumerictelemetry",
    UTILITY_CONSUMPTION: READ_NUMERIC_HISTORY,
    UTILITY_PRODUCTION: READ_NUMERIC_HISTORY,
    UTILITY_PEAK_DEMAND: READ_NUMERIC_HISTORY,
    EQUIPMENT_FEATURE: "configuration.view_equipmentasset",
    INDICATOR_FEATURE: "business.view_derivedmetric",
    EMISSIONS_FEATURE: "business.view_emissioninventoryresult",
    ALERT_FEATURE: "alerts.view_alertinstance",
    NOTIFICATION_FEATURE: "alerts.view_alertinstance",
    MAINTENANCE_FEATURE: "maintenance.view_workorder",
}


@dataclass(frozen=True)
class DashboardTemplate:
    code: str
    version: int
    name: str
    description: str
    route: str
    icon: str
    features: tuple  # applicable features; the first is the default navigation feature
    kinds: dict  # group -> allowed widget kinds
    required: tuple  # each entry: (group, kinds); at least one widget must match
    recommended: tuple = ()  # (group, kind) pairs reported when absent
    utility: str | None = None
    scopes: tuple = SCOPES
    extra: dict = field(default_factory=dict)

    def metadata(self):
        return {
            "code": self.code,
            "version": self.version,
            "name": self.name,
            "description": self.description,
            "route": self.route,
            "icon": self.icon,
            "utility": self.utility,
            "scopes": list(self.scopes),
            "navigation_features": list(self.features),
            "widgets": {group: sorted(kinds) for group, kinds in self.kinds.items()},
            "required": [
                {"group": group, "kinds": sorted(kinds)} for group, kinds in self.required
            ],
            "recommended": [{"group": group, "kind": kind} for group, kind in self.recommended],
        }


def _utility_template(code, name):
    return DashboardTemplate(
        code=code,
        version=1,
        name=name,
        description=f"{name} consumption, production, demand, equipment and alerts.",
        route="utility",
        icon="utility",
        features=(UTILITY_CONSUMPTION, UTILITY_PRODUCTION, EQUIPMENT_FEATURE),
        kinds={
            "device": UTILITY_KINDS | HISTORY | LATEST,
            "analytics": ROLLUPS,
            "equipment": EQUIPMENT_ALL,
            "operations": frozenset(ALERTS),
        },
        required=(("device", UTILITY_KINDS), ("analytics", ROLLUPS)),
        recommended=(("device", "consumption"), ("analytics", "rollup_trend")),
        utility=code.upper(),
    )


TEMPLATES = {
    template.code: template
    for template in (
        DashboardTemplate(
            code="general",
            version=1,
            name="General dashboard",
            description="Mixed summary of any registered widget the organization licenses.",
            route="dashboard",
            icon="dashboard",
            features=(
                BMS_TELEMETRY,
                UTILITY_CONSUMPTION,
                EQUIPMENT_FEATURE,
                ALERT_FEATURE,
                MAINTENANCE_FEATURE,
            ),
            kinds={
                "device": LATEST | HISTORY | UTILITY_KINDS,
                "indicator": frozenset({"indicator"}),
                "analytics": ROLLUPS | {"emissions"},
                "operations": OPERATIONS_ALL,
                "equipment": EQUIPMENT_ALL,
            },
            required=tuple(
                (group, kinds)
                for group, kinds in (
                    ("device", LATEST | HISTORY | UTILITY_KINDS),
                    ("indicator", frozenset({"indicator"})),
                    ("analytics", ROLLUPS | {"emissions"}),
                    ("operations", OPERATIONS_ALL),
                    ("equipment", EQUIPMENT_ALL),
                )
            ),
        ),
        DashboardTemplate(
            code="executive",
            version=1,
            name="Executive dashboard",
            description="Organization totals, indicators, emissions and operational exceptions.",
            route="executive_dashboard",
            icon="chart",
            features=(UTILITY_CONSUMPTION, INDICATOR_FEATURE, EMISSIONS_FEATURE),
            kinds={
                "device": UTILITY_KINDS,
                "indicator": frozenset({"indicator"}),
                "analytics": ROLLUPS | {"emissions"},
                "operations": frozenset(
                    {"active_alerts", "critical_alerts", "open_work_orders", "overdue_work_orders"}
                ),
                "equipment": frozenset({"availability", "availability_comparison"}) | RATIO_WIDGETS,
            },
            required=(
                ("analytics", ROLLUPS | {"emissions"}),
                ("indicator", frozenset({"indicator"})),
                ("device", UTILITY_KINDS),
            ),
            recommended=(("analytics", "emissions"), ("operations", "critical_alerts")),
            scopes=("organization",),
        ),
        DashboardTemplate(
            code="utility_overview",
            version=1,
            name="Utility overview",
            description="Cross-utility consumption, production, distribution and efficiency.",
            route="utility_overview",
            icon="utility",
            features=(UTILITY_CONSUMPTION, UTILITY_PRODUCTION),
            kinds={
                "device": UTILITY_KINDS,
                "analytics": ROLLUPS,
                "equipment": RATIO_WIDGETS,
            },
            required=(("analytics", ROLLUPS), ("device", UTILITY_KINDS)),
            recommended=(("analytics", "rollup_total"),),
        ),
        _utility_template("electricity", "Electricity"),
        _utility_template("water", "Water"),
        _utility_template("natural_gas", "Natural gas"),
        _utility_template("diesel", "Diesel"),
        _utility_template("steam", "Steam"),
        _utility_template("compressed_air", "Compressed air"),
        _utility_template("thermal_energy", "Thermal energy"),
        DashboardTemplate(
            code="utility_systems",
            version=1,
            name="Utility systems",
            description="Utility system equipment performance, readiness and exceptions.",
            route="utility_system",
            icon="equipment",
            features=(EQUIPMENT_FEATURE,),
            kinds={
                "equipment": EQUIPMENT_ALL,
                "device": UTILITY_KINDS | LATEST | HISTORY,
                "operations": frozenset(ALERTS | ORDERS),
            },
            required=(("equipment", EQUIPMENT_ALL),),
            recommended=(("equipment", "readiness"), ("equipment", "availability")),
        ),
        DashboardTemplate(
            code="equipment_monitoring",
            version=1,
            name="Equipment monitoring",
            description="Runtime, availability, efficiency, readiness and freshness per asset.",
            route="industrial_monitoring",
            icon="equipment",
            features=(EQUIPMENT_FEATURE,),
            kinds={
                "equipment": EQUIPMENT_ALL,
                "device": LATEST | HISTORY,
                "operations": frozenset(ALERTS | ORDERS),
            },
            required=(("equipment", EQUIPMENT_ALL),),
            recommended=(("equipment", "runtime"), ("equipment", "freshness")),
        ),
        DashboardTemplate(
            code="industrial_monitoring",
            version=1,
            name="Industrial monitoring",
            description="Live and historical process measurements with equipment status.",
            route="industrial_monitoring",
            icon="equipment",
            features=(BMS_TELEMETRY, EQUIPMENT_FEATURE),
            kinds={
                "device": LATEST | HISTORY,
                "equipment": EQUIPMENT_STATUS | EQUIPMENT_PERIOD,
                "operations": frozenset(ALERTS),
            },
            required=(("device", LATEST | HISTORY),),
            recommended=(("equipment", "freshness"),),
        ),
        DashboardTemplate(
            code="environmental_bms",
            version=1,
            name="Environmental and BMS monitoring",
            description="Temperature, humidity, air quality and building system states.",
            route="dashboard",
            icon="chart",
            features=(BMS_TELEMETRY,),
            kinds={
                "device": LATEST | HISTORY,
                "equipment": EQUIPMENT_STATUS,
                "operations": frozenset(ALERTS),
            },
            required=(("device", LATEST | HISTORY),),
            recommended=(("device", "line"), ("operations", "active_alerts")),
        ),
        DashboardTemplate(
            code="business_intelligence",
            version=1,
            name="Business intelligence",
            description="Derived indicators, rollups and equipment ratios.",
            route="analytics",
            icon="chart",
            features=(INDICATOR_FEATURE,),
            kinds={
                "indicator": frozenset({"indicator"}),
                "analytics": ROLLUPS,
                "equipment": RATIO_WIDGETS,
            },
            required=(("indicator", frozenset({"indicator"})),),
            recommended=(("analytics", "rollup_trend"),),
        ),
        DashboardTemplate(
            code="esg_sustainability",
            version=1,
            name="ESG and sustainability",
            description="Emission inventories by scope with supporting indicators.",
            route="sustainability",
            icon="chart",
            features=(EMISSIONS_FEATURE,),
            kinds={
                "analytics": frozenset({"emissions"}),
                "indicator": frozenset({"indicator"}),
            },
            required=(("analytics", frozenset({"emissions"})),),
            recommended=(("indicator", "indicator"),),
        ),
        DashboardTemplate(
            code="alerts_events",
            version=1,
            name="Alerts and events",
            description="Active, critical and unacknowledged alerts with severity.",
            route="operations",
            icon="alarm",
            features=(ALERT_FEATURE,),
            kinds={"operations": frozenset(ALERTS)},
            required=(("operations", frozenset(ALERTS)),),
            recommended=(("operations", "critical_alerts"), ("operations", "alert_severity")),
        ),
        DashboardTemplate(
            code="notifications",
            version=1,
            name="Notifications",
            description="Unread notification summary for the current recipient.",
            route="operations",
            icon="alarm",
            features=(NOTIFICATION_FEATURE,),
            kinds={"operations": INBOX},
            required=(("operations", INBOX),),
        ),
        DashboardTemplate(
            code="maintenance_work_orders",
            version=1,
            name="Maintenance and work orders",
            description="Open, overdue and status distribution of scoped work orders.",
            route="operations",
            icon="settings",
            features=(MAINTENANCE_FEATURE,),
            kinds={
                "operations": frozenset(ORDERS),
                "equipment": EQUIPMENT_STATUS | EQUIPMENT_PERIOD,
            },
            required=(("operations", frozenset(ORDERS)),),
            recommended=(("operations", "overdue_work_orders"),),
        ),
    )
}


def catalog():
    return [template.metadata() for template in TEMPLATES.values()]


def _canonical_uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def _widget_utility_codes(organization, group, widget):
    """Return the utility categories a widget's sources belong to; None if not determinable."""
    if group == "equipment":
        assets = widget.get("assets") or [widget.get("asset")]
        rows = EquipmentAsset.objects.filter(
            public_id__in=assets, device__organization=organization
        ).select_related("system__utility")
        return {row.system.utility.code for row in rows}
    if group == "device":
        device = Device.objects.filter(
            public_id=widget.get("device"), organization=organization
        ).first()
        if device is None:
            return set()
        systems = UtilitySystem.objects.filter(
            Q(assets__device=device)
            | Q(
                assets__in=EquipmentMeasurementBinding.objects.filter(device=device).values("asset")
            ),
            site__organization=organization,
        )
        return set(systems.values_list("utility__code", flat=True))
    if group == "analytics":
        revision = UtilityRollupRevision.objects.filter(
            public_id=widget.get("revision"), organization=organization
        ).first()
        if revision is None:
            return set()
        return set(
            Utility.objects.filter(public_id=revision.definition.get("utility")).values_list(
                "code", flat=True
            )
        )
    if group == "operations":
        filters = widget.get("filters")
        if not isinstance(filters, dict):
            return set()
        if "utility_system" in filters:
            return set(
                UtilitySystem.objects.filter(
                    public_id=filters["utility_system"], site__organization=organization
                ).values_list("utility__code", flat=True)
            )
        if "equipment" in filters:
            return _widget_utility_codes(organization, "equipment", {"asset": filters["equipment"]})
        return set()
    return None


def _widget_feature(organization, group, widget):
    kind = widget["kind"]
    if kind in ROLLUPS:
        revision = UtilityRollupRevision.objects.filter(
            public_id=widget.get("revision"), organization=organization
        ).first()
        operation = revision.definition.get("operation") if revision else None
        return ROLLUP_OPERATIONS.get(operation, UTILITY_CONSUMPTION)
    return KIND_FEATURES[kind]


def _layout(widgets):
    """Place widgets without explicit layout below any explicitly placed widgets."""
    occupied_rows = [w["layout"]["y"] + w["layout"]["height"] for w in widgets if "layout" in w]
    y, x = max(occupied_rows, default=0), 0
    placed = []
    for widget in widgets:
        if "layout" in widget:
            placed.append(widget["layout"])
            continue
        if widget["kind"] in WIDE_KINDS:
            if x:
                y, x = y + 2, 0
            placed.append({"x": 0, "y": y, "width": 12, "height": 3})
            y += 3
            continue
        placed.append({"x": x, "y": y, "width": 4, "height": 2})
        x += 4
        if x == 12:
            y, x = y + 2, 0
    return placed


def _render_instance(organization, instance, features, groups):
    if not isinstance(instance, dict) or not (
        {"template", "version", "code", "label", "widgets"}
        <= instance.keys()
        <= {"template", "version", "code", "label", "widgets", "navigation", "scopes"}
    ):
        raise ValueError("Each template instance needs template, version, code, label and widgets.")
    template = (
        TEMPLATES.get(instance["template"]) if isinstance(instance["template"], str) else None
    )
    if template is None:
        raise ValueError(f"Unknown dashboard template {instance['template']!r}.")
    if instance["version"] != template.version:
        raise ValueError(f"Template {template.code} supports version {template.version} only.")
    code, label = instance["code"], instance["label"]
    if not _code(code) or "." in code or not _label(label):
        raise ValueError("Template instance codes must be simple lowercase identifiers.")
    scopes = instance.get("scopes", list(template.scopes))
    if (
        not isinstance(scopes, list)
        or not scopes
        or len(set(scopes)) != len(scopes)
        or any(scope not in template.scopes for scope in scopes)
    ):
        raise ValueError(f"Template {template.code} applies to scopes {list(template.scopes)}.")
    navigation = instance.get("navigation", {})
    if not isinstance(navigation, dict) or navigation.keys() - {"group", "order", "feature"}:
        raise ValueError("Template navigation accepts group, order and feature.")
    nav_feature = navigation.get("feature", template.features[0])
    if nav_feature not in template.features:
        raise ValueError(
            f"Template {template.code} navigation uses one of {list(template.features)}."
        )
    if nav_feature not in features:
        raise ValueError(f"Template {template.code} requires the {nav_feature} feature.")
    order = navigation.get("order", 100)
    if type(order) is not int or not 0 <= order <= 10000:
        raise ValueError("Navigation order must be an integer from 0 to 10,000.")
    parent = navigation.get("group")
    if parent is not None and parent not in groups:
        raise ValueError(f"Navigation group {parent!r} is not declared.")

    widgets = instance["widgets"]
    if not isinstance(widgets, list) or not 1 <= len(widgets) <= 20:
        raise ValueError("A template instance needs between 1 and 20 widgets.")
    by_group = {}
    for widget in widgets:
        if (
            not isinstance(widget, dict)
            or not {"group", "code", "label", "kind"} <= widget.keys()
            or widget["group"] not in GROUPS
            or not isinstance(widget["kind"], str)
        ):
            raise ValueError("Each widget needs a group, code, label and kind.")
        group, kind = widget["group"], widget["kind"]
        if kind not in template.kinds.get(group, ()):
            raise ValueError(f"Template {template.code} does not offer {group} widget {kind!r}.")
        feature = _widget_feature(organization, group, widget)
        if feature not in features:
            raise ValueError(f"Widget {widget['code']!r} requires the {feature} feature.")
        if "layout" in widget and (
            not isinstance(widget["layout"], dict)
            or widget["layout"].keys() != {"x", "y", "width", "height"}
        ):
            raise ValueError("A widget layout needs x, y, width and height.")
        if template.utility:
            utilities = _widget_utility_codes(organization, group, widget)
            if utilities is not None and utilities != {template.utility}:
                raise ValueError(
                    f"Widget {widget['code']!r} must bind {UTILITIES[template.utility]} "
                    "utility system sources only."
                )
        by_group.setdefault(group, []).append(widget)
    if not any(
        widget["kind"] in kinds
        for group, kinds in template.required
        for widget in by_group.get(group, [])
    ):
        options = ", ".join(f"{group}:{sorted(kinds)}" for group, kinds in template.required)
        raise ValueError(f"Template {template.code} requires at least one of {options}.")

    dashboards = {}
    for group, entries in by_group.items():
        rendered = []
        for widget, position in zip(entries, _layout(entries), strict=True):
            body = {
                key: value
                for key, value in widget.items()
                if key not in {"group", "layout"} and not (group == "indicator" and key == "kind")
            }
            rendered.append({**body, **position})
        dashboards[GROUPS[group]] = {"code": code, "label": label, "widgets": rendered}
    node = {
        "code": TEMPLATE_PREFIX + code,
        "label": label,
        "icon": template.icon,
        "route": template.route,
        "feature": nav_feature,
        "permission": NAVIGATION_PERMISSIONS[nav_feature],
        "children": [],
        "order": order,
        "scopes": scopes,
    }
    record = {"instance": code, "template": template.code, "version": template.version}
    return record, dashboards, node, parent


def _without_template_items(definition):
    """Remove navigation and dashboards previously generated by templates."""
    owned = {record["instance"] for record in definition.get("templates", [])}
    owned_nodes = {TEMPLATE_PREFIX + code for code in owned}

    def strip(nodes):
        kept = []
        for node in nodes:
            if node["code"] in owned_nodes or (
                node["code"].startswith(GROUP_PREFIX) and node["route"] is None
            ):
                continue
            kept.append({**node, "children": strip(node["children"])})
        return kept

    result = {"navigation": strip(definition["navigation"])}
    for key in GROUPS.values():
        if key in definition:
            result[key] = [
                dashboard for dashboard in definition[key] if dashboard["code"] not in owned
            ]
    return result


def _node_codes(nodes):
    for node in nodes:
        yield node["code"]
        yield from _node_codes(node["children"])


def render_templates(organization, manifest):
    """Render a manifest to a complete workspace definition without saving it."""
    if not isinstance(manifest, dict) or not (
        {"schema", "instances"} <= manifest.keys() <= {"schema", "base", "groups", "instances"}
    ):
        raise ValueError("A template manifest needs schema and instances.")
    if manifest["schema"] != SCHEMA:
        raise ValueError(f"Use manifest schema {SCHEMA}.")
    base = manifest.get("base", "empty")
    if base not in {"empty", "published"}:
        raise ValueError("Manifest base must be empty or published.")
    instances = manifest["instances"]
    if not isinstance(instances, list) or not 1 <= len(instances) <= MAX_INSTANCES:
        raise ValueError(f"Use between 1 and {MAX_INSTANCES} template instances.")
    groups = {}
    for group in manifest.get("groups", []):
        if (
            not isinstance(group, dict)
            or group.keys() != {"code", "label", "icon", "order"}
            or not _code(group["code"])
            or "." in group["code"]
            or group["code"] in groups
            or not _label(group["label"])
            or group["icon"] not in ICONS
            or type(group["order"]) is not int
        ):
            raise ValueError("Navigation groups need a unique code, label, icon and order.")
        groups[group["code"]] = group
    features = effective_capabilities(organization.tenant).features

    definition = {"navigation": [], "dashboards": []}
    if base == "published":
        published = (
            WorkspaceRevision.objects.filter(organization=organization, published_at__isnull=False)
            .order_by("-version")
            .first()
        )
        if published is not None:
            definition = _without_template_items(deepcopy(published.definition))
            definition.setdefault("dashboards", [])
    existing_codes = set(_node_codes(definition["navigation"]))
    generated = {TEMPLATE_PREFIX + item["code"] for item in instances if isinstance(item, dict)}
    generated |= {GROUP_PREFIX + code for code in groups}
    if conflicts := existing_codes & generated:
        raise ValueError(f"Navigation codes {sorted(conflicts)} conflict with the workspace.")
    records, seen, children = [], set(), {code: [] for code in groups}
    for instance in instances:
        record, dashboards, node, parent = _render_instance(
            organization, instance, features, groups
        )
        if record["instance"] in seen:
            raise ValueError(f"Template instance {record['instance']!r} is repeated.")
        seen.add(record["instance"])
        for key, dashboard in dashboards.items():
            current = definition.setdefault(key, [])
            if any(entry["code"] == dashboard["code"] for entry in current):
                raise ValueError(
                    f"Dashboard {dashboard['code']!r} conflicts with an existing {key} entry."
                )
            current.append(dashboard)
        records.append(record)
        if parent is None:
            definition["navigation"].append(node)
        else:
            children[parent].append(node)
    for code, group in groups.items():
        if children[code]:
            definition["navigation"].append(
                {
                    "code": GROUP_PREFIX + code,
                    "label": group["label"],
                    "icon": group["icon"],
                    "route": None,
                    "feature": None,
                    "permission": None,
                    "children": children[code],
                    "order": group["order"],
                }
            )
    definition["templates"] = records
    return definition


def _definition_widgets(definition):
    for group, key in GROUPS.items():
        for dashboard in definition.get(key, []):
            for widget in dashboard["widgets"]:
                yield group, dashboard["code"], widget


def _widget_readiness(organization, group, widget):
    if group == "device":
        device = Device.objects.filter(
            public_id=widget["device"], organization=organization, is_active=True
        ).first()
        measurement = (
            DeviceModelMetric.objects.filter(
                public_id=widget["metric"], device_model_id=device.device_model_id, is_active=True
            ).first()
            if device
            else None
        )
        if measurement is None:
            return "INVALID_BINDING"
        return measurement_collection_state(device, measurement)
    if group == "equipment" and "assets" in widget:
        states = [
            _widget_readiness(
                organization,
                group,
                {
                    **{key: value for key, value in widget.items() if key != "assets"},
                    "kind": COMPARISONS[widget["kind"]],
                    "asset": asset,
                },
            )
            for asset in widget["assets"]
        ]
        blocking = [state for state in states if state in BLOCKING_STATES]
        return blocking[0] if blocking else states[0]
    if group == "equipment":
        asset = (
            EquipmentAsset.objects.filter(
                public_id=widget["asset"], device__organization=organization, is_active=True
            )
            .select_related("template")
            .first()
        )
        if asset is None:
            return "INVALID_BINDING"
        fields = EQUIPMENT_FIELDS[widget["kind"]]
        roles = [
            widget[name]
            for name in ("role", "consumption_role", "production_role")
            if name in fields
        ]
        if not roles:
            roles = [
                role for role, rule in asset.template.measurement_roles.items() if rule["required"]
            ]
        bindings = {
            binding.role: binding
            for binding in asset.role_bindings.filter(role__in=roles).select_related(
                "device__site", "device__location", "device__device_model", "measurement"
            )
        }
        states = [
            measurement_collection_state(bindings[role].device, bindings[role].measurement)
            if role in bindings
            else "UNBOUND"
            for role in roles
        ]
        blocking = [state for state in states if state in BLOCKING_STATES]
        return blocking[0] if blocking else (states[0] if states else "UNBOUND")
    if group == "operations":
        return "QUERY_CONFIGURED" if "filters" in widget else "SOURCES_BOUND"
    if group == "analytics" and widget["kind"] == "emissions":
        exists = EmissionInventoryRevision.objects.filter(
            public_id=widget["revision"], organization=organization
        ).exists()
        return "DEFINITION_PUBLISHED" if exists else "INVALID_BINDING"
    return "DEFINITION_PUBLISHED"


def template_readiness(organization, definition):
    """Report per-widget data readiness and missing recommended widgets per instance."""
    by_instance = {record["instance"]: [] for record in definition.get("templates", [])}
    for group, dashboard_code, widget in _definition_widgets(definition):
        if dashboard_code in by_instance:
            by_instance[dashboard_code].append(
                {
                    "group": group,
                    "code": widget["code"],
                    "kind": widget.get("kind", "indicator"),
                    "state": _widget_readiness(organization, group, widget),
                }
            )
    result = []
    for record in definition.get("templates", []):
        template = TEMPLATES[record["template"]]
        widgets = by_instance[record["instance"]]
        present = {(entry["group"], entry["kind"]) for entry in widgets}
        result.append(
            {
                **record,
                "ready": all(entry["state"] not in BLOCKING_STATES for entry in widgets),
                "widgets": widgets,
                "missing_recommended": [
                    {"group": group, "kind": kind}
                    for group, kind in template.recommended
                    if (group, kind) not in present
                ],
            }
        )
    return result


def _organization(organization_id):
    return Organization.objects.select_related("tenant").get(
        public_id=organization_id, is_active=True, tenant__status="ACTIVE"
    )


def preview_templates(organization_id, manifest):
    organization = _organization(organization_id)
    definition = render_templates(organization, manifest)
    validate_workspace(organization, definition)
    return {"definition": definition, "readiness": template_readiness(organization, definition)}


@transaction.atomic
def apply_templates(organization_id, manifest, *, actor, publish=False):
    """Save rendered templates as a draft, or publish explicitly; unchanged input is a no-op."""
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied
    organization = Organization.objects.select_for_update().get(
        public_id=_organization(organization_id).public_id
    )
    definition = render_templates(organization, manifest)
    validate_workspace(organization, definition)
    revisions = WorkspaceRevision.objects.filter(organization=organization)
    if publish:
        current = revisions.filter(published_at__isnull=False).order_by("-version").first()
    else:
        # An identical latest revision (draft or published) needs no new draft.
        current = revisions.order_by("-version").first()
    if current is not None and current.definition == definition:
        revision, created = current, False
    else:
        revision = save_workspace(organization_id, definition, actor=actor, publish=publish)
        created = True
    return {
        "revision": revision,
        "created": created,
        "readiness": template_readiness(organization, definition),
    }


def workspace_history(organization_id, limit=20):
    organization = _organization(organization_id)
    return [
        {
            "revision": revision.public_id,
            "version": revision.version,
            "published_at": revision.published_at,
            "created_at": revision.created_at,
            "templates": revision.definition.get("templates", []),
        }
        for revision in WorkspaceRevision.objects.filter(organization=organization).order_by(
            "-version"
        )[:limit]
    ]
