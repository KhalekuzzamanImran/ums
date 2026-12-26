"""Published workspace widgets backed by the qualified equipment analytics services.

Every kind delegates to an existing calculation service. This module adds no
formulas; it validates bindings at publication and applies one authorization
path to both the widget listing and the widget data read, so a widget is listed
exactly when its data can be read.
"""

from uuid import UUID

from apps.business.services.equipment_analytics import (
    _authorized_role_bindings,
    _runtime_policy,
    consumption_intensity,
    equipment_energy_efficiency,
    equipment_periods,
    equipment_ratio_trend,
    equipment_runtime,
    equipment_runtime_trend,
    resolve_role_bindings,
)
from apps.business.services.utility_analytics import (
    ENERGY_TO_KWH,
    READ_NUMERIC_HISTORY,
    UTILITY_CONSUMPTION,
    UTILITY_PRODUCTION,
    measurement_policy,
)
from apps.capabilities.effective import BMS_TELEMETRY, feature_allows_device
from apps.configuration.models import EquipmentAsset
from apps.configuration.services.equipment_readiness import (
    authorize_readiness,
    equipment_readiness,
)
from apps.metrics.models import MetricValueType
from apps.telemetry.services.freshness import measurement_freshness
from apps.workspace.indicator_dashboards import validate_bound_dashboards
from apps.workspace.services import _published
from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.http import Http404
from rest_framework.exceptions import NotFound

TREND_KINDS = {"runtime_trend", "availability_trend", "efficiency_trend", "intensity_trend"}
RUNTIME_KINDS = {"runtime", "availability", "runtime_trend", "availability_trend"}
INTENSITY_KINDS = {"intensity", "energy_intensity", "specific_fuel_consumption", "intensity_trend"}
EFFICIENCY_KINDS = {"energy_efficiency", "efficiency_trend"}
RATIO_KINDS = INTENSITY_KINDS | EFFICIENCY_KINDS
COMPARISONS = {
    "runtime_comparison": "runtime",
    "availability_comparison": "availability",
    "efficiency_comparison": "energy_efficiency",
    "intensity_comparison": "intensity",
}
MAX_COMPARED_ASSETS = 10
KINDS = RUNTIME_KINDS | RATIO_KINDS | {"readiness", "freshness"} | COMPARISONS.keys()
WIDGET_KINDS = tuple(sorted(KINDS))
FUEL_DIMENSIONS = {"mass", "volume"}
MAX_FRESHNESS_AGE = 604800

_BASE = {"asset", "kind"}
FIELDS = {
    **dict.fromkeys(RUNTIME_KINDS, _BASE | {"role"}),
    **dict.fromkeys(RATIO_KINDS, _BASE | {"consumption_role", "production_role"}),
    "readiness": _BASE,
    "freshness": _BASE | {"role", "max_age_seconds"},
}
FIELDS.update({kind: FIELDS[base] - {"asset"} | {"assets"} for kind, base in COMPARISONS.items()})
SWITCHES = {
    **dict.fromkeys(RUNTIME_KINDS | RATIO_KINDS, ("UTILITY_ANALYTICS_API_ENABLED",)),
    "readiness": (),
    "freshness": ("BMS_TELEMETRY_API_ENABLED",),
}
SWITCHES.update({kind: SWITCHES[base] for kind, base in COMPARISONS.items()})
FIXED_UNITS = {
    "runtime": "s",
    "availability": "%",
    "energy_efficiency": "%",
    "freshness": "s",
    "runtime_trend": "s",
    "availability_trend": "%",
    "efficiency_trend": "%",
}


def _singles(widget):
    """Expand a comparison into the equivalent single-asset widgets."""
    base = COMPARISONS[widget["kind"]]
    shared = {key: value for key, value in widget.items() if key != "assets"}
    return [{**shared, "kind": base, "asset": asset} for asset in widget["assets"]]


def _roles(widget):
    kind = COMPARISONS.get(widget["kind"], widget["kind"])
    if kind in RATIO_KINDS:
        return [widget["consumption_role"], widget["production_role"]]
    if kind == "readiness":
        return []
    return [widget["role"]]


def _asset(organization, raw_id):
    return EquipmentAsset.objects.select_related("template").get(
        public_id=raw_id,
        system__site__organization=organization,
        system__site__organization__tenant__status="ACTIVE",
        system__site__is_active=True,
        system__utility__is_active=True,
        system__is_active=True,
        device__is_active=True,
        template__is_active=True,
        is_active=True,
    )


def _dimension(binding):
    unit = binding.measurement.metric.canonical_unit
    return unit.dimension if unit is not None else None


def _validate_ratio(kind, consumption, production):
    for binding, feature in ((consumption, UTILITY_CONSUMPTION), (production, UTILITY_PRODUCTION)):
        metric = binding.measurement.metric
        if (
            metric.value_type != MetricValueType.NUMERIC
            or metric.canonical_unit is None
            or not metric.canonical_unit.is_active
        ):
            raise ValueError("Ratio widgets require numeric roles with active engineering units.")
        measurement_policy(binding.measurement, feature)
    if kind in EFFICIENCY_KINDS and any(
        _dimension(binding) != "energy"
        or binding.measurement.metric.canonical_unit.code not in ENERGY_TO_KWH
        for binding in (consumption, production)
    ):
        raise ValueError("Energy efficiency requires Wh, kWh, or MWh inputs.")
    if kind == "energy_intensity" and _dimension(consumption) != "energy":
        raise ValueError("Energy intensity requires an energy consumption role.")
    if kind == "specific_fuel_consumption" and (
        _dimension(consumption) not in FUEL_DIMENSIONS or _dimension(production) != "energy"
    ):
        raise ValueError(
            "Specific fuel consumption requires a mass or volume fuel role and energy output."
        )


def validate_equipment_analytics_dashboards(organization, dashboards):
    def bind(widget):
        kind = widget["kind"]
        if isinstance(kind, str) and kind in COMPARISONS:
            assets = widget.get("assets")
            if (
                widget.keys() - {"code", "label", "x", "y", "width", "height", "display"}
                != FIELDS[kind]
                or not isinstance(assets, list)
                or not 2 <= len(assets) <= MAX_COMPARED_ASSETS
                or len(set(map(str, assets))) != len(assets)
            ):
                raise ValueError("Comparisons need 2 to 10 distinct equipment UUIDs.")
            units = set()
            for single in _singles(widget):
                bind(single)
                asset = _asset(organization, single["asset"])
                bindings = resolve_role_bindings(asset, _roles(single))
                units.add(_unit(single, bindings))
            if len(units) != 1:
                raise ValueError("Compared equipment must report results in the same unit.")
            return
        if (
            not isinstance(kind, str)
            or kind not in KINDS
            or widget.keys() - {"code", "label", "x", "y", "width", "height", "display"}
            != FIELDS[kind]
        ):
            raise ValueError("The equipment analytics kind and its bindings do not match.")
        raw_asset = widget["asset"]
        if not isinstance(raw_asset, str):
            raise ValueError("Use a canonical equipment UUID.")
        try:
            if str(UUID(raw_asset)) != raw_asset:
                raise ValueError("Use a canonical equipment UUID.")
        except ValueError as exc:
            raise ValueError("Use a canonical equipment UUID.") from exc
        roles = _roles(widget)
        if any(not isinstance(role, str) or not 1 <= len(role) <= 64 for role in roles):
            raise ValueError("Equipment roles must be non-empty bounded strings.")
        if len(set(roles)) != len(roles):
            raise ValueError("Equipment analytics require distinct measurement roles.")
        if kind == "freshness" and (
            type(widget["max_age_seconds"]) is not int
            or not 1 <= widget["max_age_seconds"] <= MAX_FRESHNESS_AGE
        ):
            raise ValueError("Maximum age must be between 1 and 604,800 seconds.")
        try:
            asset = _asset(organization, raw_asset)
            bindings = resolve_role_bindings(asset, roles) if roles else {}
        except (ObjectDoesNotExist, PermissionDenied) as exc:
            raise ValueError("Equipment or role is unavailable in this organization.") from exc
        if kind in RUNTIME_KINDS:
            measurement = bindings[roles[0]].measurement
            if measurement.metric.value_type != MetricValueType.STATE:
                raise ValueError("Runtime widgets require a state role.")
            _runtime_policy(measurement)
        elif kind in RATIO_KINDS:
            _validate_ratio(kind, bindings[roles[0]], bindings[roles[1]])

    distinct = []
    for fields in FIELDS.values():
        if fields not in distinct:
            distinct.append(fields)
    validate_bound_dashboards(dashboards, tuple(distinct), bind)


def _authorize(request, widget):
    """Authorize every source of one widget, raising PermissionDenied when any is denied."""
    from api.v1.equipment import _equipment_scope

    kind = widget["kind"]
    if kind in COMPARISONS:
        # Every compared asset must be readable; partial comparisons are never shown.
        results = [_authorize(request, single) for single in _singles(widget)]
        return results[0][0], None, [bindings for _, _, bindings in results]
    if not settings.EQUIPMENT_API_ENABLED or not all(
        getattr(settings, name) for name in SWITCHES[kind]
    ):
        raise PermissionDenied
    try:
        organization, asset = _equipment_scope(request, widget["asset"])
    except (Http404, NotFound) as exc:
        raise PermissionDenied from exc
    user, location = request.user, request.location_context
    if kind == "readiness":
        return (
            organization,
            asset,
            authorize_readiness(user, organization, asset, location=location),
        )
    roles = _roles(widget)
    bindings = _authorized_role_bindings(user, organization, asset, roles, location)
    if kind in RUNTIME_KINDS:
        grants = [(BMS_TELEMETRY, "telemetry.view_statetelemetry")]
    elif kind == "freshness":
        value_type = bindings[roles[0]].measurement.metric.value_type.lower()
        grants = [(BMS_TELEMETRY, f"telemetry.view_latest{value_type}telemetry")]
    else:
        grants = [
            (UTILITY_CONSUMPTION, READ_NUMERIC_HISTORY),
            (UTILITY_PRODUCTION, READ_NUMERIC_HISTORY),
        ]
    for role, (feature, permission) in zip(roles, grants, strict=True):
        if not feature_allows_device(
            user, organization, bindings[role].device, feature, permission
        ):
            raise PermissionDenied
    return organization, asset, bindings


def _unit(widget, bindings):
    kind = widget["kind"]
    if kind in COMPARISONS:
        return _unit(_singles(widget)[0], bindings[0])
    if kind in FIXED_UNITS:
        return FIXED_UNITS[kind]
    if kind in INTENSITY_KINDS:
        consumption, production = (
            bindings[role].measurement.metric.canonical_unit for role in _roles(widget)
        )
        if consumption is not None and production is not None:
            return f"{consumption.symbol}/{production.symbol}"
    return None


def visible_equipment_analytics_dashboards(request):
    visible = []
    for dashboard in _published(request.organization).get("equipment_analytics_dashboards", []):
        widgets = []
        for widget in dashboard["widgets"]:
            try:
                _, _, bindings = _authorize(request, widget)
            except (PermissionDenied, ObjectDoesNotExist):
                continue
            widgets.append({**widget, "unit": _unit(widget, bindings)})
        if widgets:
            visible.append({**dashboard, "widgets": widgets})
    return visible


def _envelope(kind, **values):
    return {
        "kind": kind,
        "value": None,
        "unit": None,
        "start": None,
        "end": None,
        "evaluated_at": None,
        "sources": [],
        "roles": None,
        "buckets": None,
        "comparison": None,
        **values,
    }


def _trend(request, widget, organization, asset, *, start, end, bucket_hours):
    kind, user, location = widget["kind"], request.user, request.location_context
    if kind in RUNTIME_KINDS:
        result = equipment_runtime_trend(
            user,
            organization,
            asset,
            location=location,
            role=widget["role"],
            start=start,
            end=end,
            bucket_hours=bucket_hours,
        )
        field = "runtime_seconds" if kind == "runtime_trend" else "availability_percent"
        buckets = [
            {
                "start": bucket["start"],
                "end": bucket["end"],
                "value": bucket[field],
                "completeness": bucket["completeness"],
            }
            for bucket in result["buckets"]
        ]
        sources = [
            {
                "role": widget["role"],
                "device": result["device"],
                "metric": result["metric"],
                "quantity": None,
                "unit": None,
                "completeness": _trend_completeness(buckets),
                "quality": None,
                "observed_at": None,
            }
        ]
        unit = FIXED_UNITS[kind]
    else:
        result = equipment_ratio_trend(
            user,
            organization,
            asset,
            location=location,
            consumption_role=widget["consumption_role"],
            production_role=widget["production_role"],
            start=start,
            end=end,
            bucket_hours=bucket_hours,
            efficiency=kind == "efficiency_trend",
        )
        buckets = [
            {
                "start": bucket["start"],
                "end": bucket["end"],
                "value": bucket["quantity"],
                "completeness": bucket["completeness"],
            }
            for bucket in result["buckets"]
        ]
        sources = [
            {
                "role": role,
                "device": source["device"],
                "metric": source["metric"],
                "quantity": None,
                "unit": source["unit"],
                "completeness": _trend_completeness(source["buckets"]),
                "quality": None,
                "observed_at": None,
            }
            for role, source in result["sources"].items()
        ]
        unit = result["unit"]
    return _envelope(
        kind,
        unit=unit,
        completeness=_trend_completeness(buckets),
        start=start,
        end=end,
        sources=sources,
        buckets=buckets,
    )


def _trend_completeness(buckets):
    return "COMPLETE" if all(b["completeness"] == "COMPLETE" for b in buckets) else "PARTIAL"


def _compare(request, widget, *, start, end, bucket_hours):
    if start is None or end is None or bucket_hours is not None:
        raise ValueError("Comparisons require start and end and do not accept buckets.")
    _authorize(request, widget)
    entries = []
    for single in _singles(widget):
        result = _read(request, single, start=start, end=end)
        entries.append(
            {
                "asset": single["asset"],
                "value": result["value"],
                "unit": result["unit"],
                "completeness": result["completeness"],
            }
        )
    complete = all(entry["completeness"] == "COMPLETE" for entry in entries)
    return _envelope(
        widget["kind"],
        unit=entries[0]["unit"],
        completeness="COMPLETE" if complete else "PARTIAL",
        start=start,
        end=end,
        comparison=entries,
    )


def _read(request, widget, *, start, end, bucket_hours=None):
    if widget["kind"] in COMPARISONS:
        return _compare(request, widget, start=start, end=end, bucket_hours=bucket_hours)
    organization, asset, bindings = _authorize(request, widget)
    user, location, kind = request.user, request.location_context, widget["kind"]
    if kind in RUNTIME_KINDS | RATIO_KINDS and (start is None or end is None):
        raise ValueError("Period widgets require start and end timestamps.")
    if (bucket_hours is not None) != (kind in TREND_KINDS):
        raise ValueError("Specify bucket_hours for trend widgets only.")
    if kind in TREND_KINDS:
        return _trend(
            request, widget, organization, asset, start=start, end=end, bucket_hours=bucket_hours
        )
    if kind == "readiness":
        result = equipment_readiness(user, organization, asset, location=location)
        return _envelope(
            kind,
            completeness="CONFIGURED" if result["configured"] else "NOT_CONFIGURED",
            roles=result["roles"],
        )
    if kind == "freshness":
        role = widget["role"]
        binding = bindings[role]
        result = measurement_freshness(
            user,
            organization,
            binding.device,
            binding.measurement.public_id,
            widget["max_age_seconds"],
        )
        return _envelope(
            kind,
            value=None if result["age_seconds"] is None else str(result["age_seconds"]),
            unit="s",
            completeness=result["status"],
            evaluated_at=result["evaluated_at"],
            sources=[
                {
                    "role": role,
                    "device": result["device"],
                    "metric": result["metric"],
                    "quantity": None,
                    "unit": None,
                    "completeness": result["status"],
                    "quality": result["quality"],
                    "observed_at": result["observed_at"],
                }
            ],
        )
    if kind in RUNTIME_KINDS:
        role = widget["role"]
        result = equipment_runtime(
            user, organization, asset, location=location, role=role, start=start, end=end
        )
        field = "runtime_seconds" if kind == "runtime" else "availability_percent"
        return _envelope(
            kind,
            value=result[field],
            unit=FIXED_UNITS[kind],
            completeness=result["completeness"],
            start=start,
            end=end,
            sources=[
                {
                    "role": role,
                    "device": result["device"],
                    "metric": result["metric"],
                    "quantity": None,
                    "unit": None,
                    "completeness": result["completeness"],
                    "quality": None,
                    "observed_at": None,
                }
            ],
        )
    consumption_role, production_role = _roles(widget)
    periods = equipment_periods(
        user,
        organization,
        asset,
        location=location,
        inputs={consumption_role: "consumption", production_role: "production"},
        start=start,
        end=end,
    )
    calculate = (
        equipment_energy_efficiency if kind == "energy_efficiency" else consumption_intensity
    )
    result = calculate(periods[consumption_role], periods[production_role])
    return _envelope(
        kind,
        value=result["quantity"],
        unit=result["unit"],
        completeness=result["completeness"],
        start=start,
        end=end,
        sources=[
            {
                "role": role,
                "device": periods[role]["device"],
                "metric": periods[role]["metric"],
                "quantity": periods[role]["quantity"],
                "unit": periods[role]["unit"],
                "completeness": periods[role]["completeness"],
                "quality": None,
                "observed_at": None,
            }
            for role in (consumption_role, production_role)
        ],
    )


def read_equipment_analytics_widget(
    request, dashboard_code, widget_code, *, start, end, bucket_hours=None
):
    for dashboard in _published(request.organization).get("equipment_analytics_dashboards", []):
        if dashboard["code"] != dashboard_code:
            continue
        for widget in dashboard["widgets"]:
            if widget["code"] == widget_code:
                return _read(request, widget, start=start, end=end, bucket_hours=bucket_hours)
    raise PermissionDenied
