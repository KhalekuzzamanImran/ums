from datetime import timedelta
from uuid import UUID

from apps.audit.services.writer import AuditWriter
from apps.business.services.utility_analytics import (
    READ_NUMERIC_HISTORY,
    UTILITY_CONSUMPTION,
    UTILITY_PEAK_DEMAND,
    UTILITY_PRODUCTION,
    measurement_policy,
    scoped_utility_period,
)
from apps.capabilities.effective import BMS_TELEMETRY, effective_capabilities, feature_allows_device
from apps.capabilities.registry import CODE
from apps.devices.models import Device
from apps.metrics.models import DeviceModelMetric, MetricValueType
from apps.organizations.models import Organization
from apps.organizations.services.access import PermissionService, ResourceScope
from apps.telemetry.services.bms_read import read_bms
from apps.workspace.models import WorkspaceRevision
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

ROUTES = {
    "dashboard",
    "executive_dashboard",
    "utility_overview",
    "utility",
    "utility_system",
    "industrial_monitoring",
    "operations",
    "sustainability",
    "analytics",
    "reports",
    "admin",
}
ICONS = {"dashboard", "utility", "equipment", "chart", "alarm", "document", "settings"}
SCOPES = ("organization", "site", "location")
NAVIGATION_FIELDS = {"code", "label", "icon", "route", "feature", "permission", "children", "order"}
DISPLAY_FORMATS = {"number", "percent", "duration", "state"}
THRESHOLD_LEVELS = {"warning", "critical"}
WIDGETS = {
    "kpi": "latest",
    "numeric": "latest",
    "status": "latest",
    "gauge": "latest",
    "line": "history",
    "bar": "history",
    "area": "history",
    "table": "history",
}
UTILITY_WIDGETS = {
    "consumption": UTILITY_CONSUMPTION,
    "peak_demand": UTILITY_PEAK_DEMAND,
    "production": UTILITY_PRODUCTION,
}


def _validate_utility_binding(binding, feature):
    metric = binding.metric
    if (
        metric.value_type != MetricValueType.NUMERIC
        or metric.canonical_unit is None
        or not metric.canonical_unit.is_active
    ):
        raise ValueError("A utility widget needs an active numeric measurement and unit.")
    measurement_policy(binding, feature)


def _label(value):
    return isinstance(value, str) and 1 <= len(value.strip()) <= 120


def _code(value):
    return isinstance(value, str) and len(value) <= 100 and CODE.fullmatch(value)


def validate_display(widget):
    """Validate optional presentation hints; they never change calculation results."""
    if "display" not in widget:
        return
    display = widget["display"]
    limits = {"refresh_seconds": (5, 86400), "time_range_hours": (1, 744), "decimals": (0, 6)}
    if (
        not isinstance(display, dict)
        or not display
        or display.keys() - (limits.keys() | {"format", "thresholds"})
    ):
        raise ValueError("Unsupported widget display settings.")
    for key, (low, high) in limits.items():
        if key in display and (type(display[key]) is not int or not low <= display[key] <= high):
            raise ValueError(f"Display {key} must be an integer from {low} to {high}.")
    if "format" in display and display["format"] not in DISPLAY_FORMATS:
        raise ValueError("Unsupported display format.")
    thresholds = display.get("thresholds", [])
    if not isinstance(thresholds, list) or len(thresholds) > 5:
        raise ValueError("Use at most five display thresholds.")
    for threshold in thresholds:
        if (
            not isinstance(threshold, dict)
            or threshold.keys() != {"value", "level"}
            or type(threshold["value"]) not in (int, float)
            or threshold["value"] != threshold["value"]
            or abs(threshold["value"]) == float("inf")
            or threshold["level"] not in THRESHOLD_LEVELS
        ):
            raise ValueError(
                "Display thresholds need a finite value and a warning or critical level."
            )


def validate_widget_layout(widget, occupied):
    x, y, w, h = (widget[key] for key in ("x", "y", "width", "height"))
    if (
        any(type(value) is not int for value in (x, y, w, h))
        or min(x, y) < 0
        or min(w, h) < 1
        or x + w > 12
        or y + h > 100
    ):
        raise ValueError("Widget is outside the grid.")
    cells = {(i, j) for i in range(x, x + w) for j in range(y, y + h)}
    if cells & occupied:
        raise ValueError("Widgets overlap.")
    occupied.update(cells)


def validate_definition(definition):
    required = {"navigation", "dashboards"}
    if not isinstance(definition, dict) or not required <= definition.keys() <= required | {
        "indicator_dashboards",
        "analytics_dashboards",
        "operations_dashboards",
        "equipment_analytics_dashboards",
        "templates",
    }:
        raise ValueError("Expected navigation and dashboards.")
    templates = definition.get("templates", [])
    if (
        not isinstance(templates, list)
        or len(templates) > 8
        or any(
            not isinstance(record, dict)
            or record.keys() != {"instance", "template", "version"}
            or not _code(record["instance"])
            or not _code(record["template"])
            or type(record["version"]) is not int
            for record in templates
        )
        or len({record["instance"] for record in templates}) != len(templates)
    ):
        raise ValueError("Invalid template records.")
    node_codes = set()

    def nodes(items, depth):
        if not isinstance(items, list) or len(items) > 50 or (items and depth > 5):
            raise ValueError("Navigation exceeds the supported tree size.")
        for node in items:
            if not isinstance(node, dict) or not (
                NAVIGATION_FIELDS <= node.keys() <= NAVIGATION_FIELDS | {"scopes"}
            ):
                raise ValueError("Invalid navigation fields.")
            code = node["code"]
            route, icon = node["route"], node["icon"]
            # A route-less group may omit its own grant; its children decide visibility.
            group = route is None and node["feature"] is None and node["permission"] is None
            if (
                not _code(code)
                or code in node_codes
                or len(node_codes) >= 200
                or not _label(node["label"])
                or not isinstance(icon, str)
                or icon not in ICONS
                or (route is not None and (not isinstance(route, str) or route not in ROUTES))
                or not (
                    group
                    or (
                        _code(node["feature"])
                        and _code(node["permission"])
                        and node["permission"].count(".") == 1
                    )
                )
                or type(node["order"]) is not int
            ):
                raise ValueError("Invalid navigation item.")
            scopes = node.get("scopes", list(SCOPES))
            if (
                not isinstance(scopes, list)
                or not scopes
                or len(set(scopes)) != len(scopes)
                or any(scope not in SCOPES for scope in scopes)
            ):
                raise ValueError(
                    "Navigation scopes must be distinct organization, site or location."
                )
            node_codes.add(code)
            nodes(node["children"], depth + 1)

    nodes(definition["navigation"], 1)
    dashboards = definition["dashboards"]
    if not isinstance(dashboards, list) or len(dashboards) > 25:
        raise ValueError("Invalid number of dashboards.")
    dashboard_codes = set()
    for dashboard in dashboards:
        if (
            not isinstance(dashboard, dict)
            or dashboard.keys() != {"code", "label", "widgets"}
            or not _code(dashboard["code"])
            or dashboard["code"] in dashboard_codes
            or not _label(dashboard["label"])
            or not isinstance(dashboard["widgets"], list)
            or len(dashboard["widgets"]) > 30
        ):
            raise ValueError("Invalid dashboard definition.")
        dashboard_codes.add(dashboard["code"])
        occupied, widget_codes = set(), set()
        for widget in dashboard["widgets"]:
            if not isinstance(widget, dict) or widget.keys() - {"display"} != {
                "code",
                "label",
                "kind",
                "device",
                "metric",
                "x",
                "y",
                "width",
                "height",
            }:
                raise ValueError("Invalid widget fields.")
            if (
                not _code(widget["code"])
                or widget["code"] in widget_codes
                or not _label(widget["label"])
                or not isinstance(widget["kind"], str)
                or widget["kind"] not in WIDGETS.keys() | UTILITY_WIDGETS.keys()
            ):
                raise ValueError("Invalid widget.")
            widget_codes.add(widget["code"])
            validate_widget_layout(widget, occupied)
            validate_display(widget)
            for field in ("device", "metric"):
                if not isinstance(widget[field], str) or str(UUID(widget[field])) != widget[field]:
                    raise ValueError("Widget bindings must use canonical UUIDs.")


def validate_workspace(organization, definition):
    """Validate a complete definition and every binding against one organization."""
    validate_definition(definition)
    for dashboard in definition["dashboards"]:
        for widget in dashboard["widgets"]:
            device = Device.objects.filter(
                organization=organization,
                public_id=widget["device"],
                is_active=True,
            ).first()
            binding = None
            if device is not None:
                binding = (
                    DeviceModelMetric.objects.filter(
                        public_id=widget["metric"],
                        device_model_id=device.device_model_id,
                        is_active=True,
                    )
                    .select_related("metric__canonical_unit")
                    .first()
                )
            if binding is None:
                raise ValueError("Widget binding is outside the organization or device model.")
            if feature := UTILITY_WIDGETS.get(widget["kind"]):
                if not binding.metric.is_active:
                    raise ValueError("The utility widget measurement must be active.")
                _validate_utility_binding(binding, feature)
    if "analytics_dashboards" in definition:
        from apps.workspace.analytics_dashboards import validate_analytics_dashboards

        validate_analytics_dashboards(organization, definition["analytics_dashboards"])
    if "indicator_dashboards" in definition:
        from apps.workspace.indicator_dashboards import validate_indicator_dashboards

        validate_indicator_dashboards(organization, definition["indicator_dashboards"])
    if "operations_dashboards" in definition:
        from apps.workspace.operations_dashboards import validate_operations_dashboards

        validate_operations_dashboards(organization, definition["operations_dashboards"])
    if "equipment_analytics_dashboards" in definition:
        from apps.workspace.equipment_analytics_dashboards import (
            validate_equipment_analytics_dashboards,
        )

        validate_equipment_analytics_dashboards(
            organization, definition["equipment_analytics_dashboards"]
        )


class RevisionConflict(Exception):
    """The caller edited a revision that is no longer the latest one."""

    def __init__(self, latest_version):
        super().__init__("The workspace changed since this revision was loaded.")
        self.latest_version = latest_version


_UNCHECKED = object()


@transaction.atomic
def save_workspace(
    organization_id, definition, *, actor, publish=False, expected_version=_UNCHECKED
):
    """Validate and append an immutable revision.

    ``expected_version`` (the latest version the editor loaded, or ``None``
    when none existed) is compared after the organization row is locked, so
    two concurrent editors cannot both succeed from the same base revision.
    """
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied
    organization = Organization.objects.select_for_update().get(
        public_id=organization_id, is_active=True, tenant__status="ACTIVE"
    )
    latest = (
        WorkspaceRevision.objects.filter(organization=organization).order_by("-version").first()
    )
    if expected_version is not _UNCHECKED and (latest.version if latest else None) != (
        expected_version
    ):
        raise RevisionConflict(latest.version if latest else None)
    validate_workspace(organization, definition)
    revision = WorkspaceRevision.objects.create(
        organization=organization,
        version=latest.version + 1 if latest else 1,
        definition=definition,
        published_at=timezone.now() if publish else None,
    )
    AuditWriter.write(
        category="WORKSPACE",
        action="PUBLISH" if publish else "DRAFT",
        actor_user=actor,
        organization=organization,
        object_type="WorkspaceRevision",
        object_id=str(revision.public_id),
    )
    return revision


def _published(organization):
    revision = (
        WorkspaceRevision.objects.filter(
            organization=organization,
            published_at__isnull=False,
        )
        .order_by("-version")
        .first()
    )
    return revision.definition if revision else {"navigation": [], "dashboards": []}


def navigation(request):
    organization = request.organization
    features = effective_capabilities(organization.tenant, read_only=True).features

    if request.location_context:
        level = "location"
    elif request.site_context:
        level = "site"
    else:
        level = "organization"

    def allowed(node):
        if level not in node.get("scopes", SCOPES):
            return False
        feature = node["feature"]
        if feature is None:
            return True
        if feature not in features or (
            feature in UTILITY_WIDGETS.values() and not settings.UTILITY_ANALYTICS_API_ENABLED
        ):
            return False
        for permission in {node["permission"], *features[feature]}:
            scope = ResourceScope.from_grants(
                PermissionService.grants(
                    request.user, organization, permission, site=request.site_context
                ),
                organization,
            )
            # Organization-wide workspace routes require org-wide grants.
            if not (request.site_context or request.location_context):
                if not scope.organization_wide:
                    return False
            elif not scope.permits(
                site=request.site_context.pk if request.site_context else None,
                location=request.location_context.pk if request.location_context else None,
            ):
                return False
        return True

    def render(nodes):
        output = []
        for node in sorted(nodes, key=lambda item: (item["order"], item["code"])):
            if allowed(node):
                children = render(node["children"])
                if node["route"] or children:
                    output.append(
                        {key: node[key] for key in ("code", "label", "icon", "route")}
                        | {"children": children}
                    )
        return output

    return render(_published(organization)["navigation"])


def visible_dashboards(request):
    organization = request.organization
    definition = _published(organization)
    devices = Device.objects.filter(organization=organization, is_active=True, site__is_active=True)
    if request.site_context:
        devices = devices.filter(site=request.site_context)
    if request.location_context:
        devices = devices.filter(location=request.location_context)
    by_id = {
        str(device.public_id): device
        for device in devices.filter(
            public_id__in={
                widget["device"]
                for dashboard in definition["dashboards"]
                for widget in dashboard["widgets"]
            }
        ).select_related("site", "location")
    }
    result = []
    for dashboard in definition["dashboards"]:
        widgets = []
        for widget in dashboard["widgets"]:
            device = by_id.get(widget["device"])
            if device is None:
                continue
            metric = (
                DeviceModelMetric.objects.filter(
                    public_id=widget["metric"],
                    device_model_id=device.device_model_id,
                    is_active=True,
                    metric__is_active=True,
                )
                .select_related("metric__canonical_unit")
                .first()
            )
            if metric is None:
                continue
            feature = UTILITY_WIDGETS.get(widget["kind"])
            if feature:
                if not settings.UTILITY_ANALYTICS_API_ENABLED:
                    continue
                try:
                    _validate_utility_binding(metric, feature)
                except ValueError:
                    continue
                permission = READ_NUMERIC_HISTORY
            else:
                feature = BMS_TELEMETRY
                model = (
                    "numerictelemetry"
                    if metric.metric.value_type == "NUMERIC"
                    else "statetelemetry"
                )
                if WIDGETS[widget["kind"]] == "latest":
                    model = "latest" + model
                permission = f"telemetry.view_{model}"
            if feature_allows_device(request.user, organization, device, feature, permission):
                widgets.append((widget, device))
        if widgets:
            result.append((dashboard["code"], dashboard["label"], widgets))
    return result


def widget_data(request, dashboard_code, widget_code, *, period=None):
    for code, _, widgets in visible_dashboards(request):
        if code != dashboard_code:
            continue
        for widget, device in widgets:
            if widget["code"] == widget_code:
                if feature := UTILITY_WIDGETS.get(widget["kind"]):
                    if period is None:
                        raise ValueError("Utility widgets require start and end timestamps.")
                    return scoped_utility_period(
                        request.user,
                        request.organization,
                        device,
                        widget["metric"],
                        feature=feature,
                        **period,
                    )
                series = WIDGETS[widget["kind"]]
                now = timezone.now()
                return read_bms(
                    request.user,
                    request.organization,
                    device,
                    series=series,
                    metric_id=widget["metric"],
                    start=now - timedelta(hours=24),
                    end=now,
                    limit=200,
                )
    raise PermissionDenied
