from datetime import timedelta
from decimal import Decimal

from apps.business.services.utility_analytics import (
    ENERGY_TO_KWH,
    MAX_ROWS,
    UTILITY_CONSUMPTION,
    UTILITY_INTERVAL_DEMAND,
    UTILITY_PEAK_DEMAND,
    UTILITY_PRODUCTION,
    scoped_utility_period,
)
from apps.capabilities.effective import BMS_TELEMETRY, feature_allows_device
from apps.configuration.services.equipment import EQUIPMENT_FEATURE
from apps.metrics.models import MetricSemantic
from apps.telemetry.models import QualityCode, StateTelemetry
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

ROLE_OPERATIONS = {
    "consumption": UTILITY_CONSUMPTION,
    "production": UTILITY_PRODUCTION,
    "observed_peak": UTILITY_PEAK_DEMAND,
    "interval_demand": UTILITY_INTERVAL_DEMAND,
}


def resolve_role_bindings(asset, roles):
    bindings = {
        binding.role: binding
        for binding in asset.role_bindings.filter(role__in=roles).select_related(
            "device__site", "device__location", "measurement__metric__canonical_unit"
        )
    }
    if bindings.keys() != set(roles):
        raise PermissionDenied
    for binding in bindings.values():
        try:
            binding.validate_for(asset)
        except ValidationError as exc:
            raise PermissionDenied from exc
    return bindings


def _authorized_role_bindings(user, organization, asset, roles, location):
    bindings = resolve_role_bindings(asset, roles)
    for binding in bindings.values():
        if (location and binding.device.location_id != location.pk) or not feature_allows_device(
            user,
            organization,
            binding.device,
            EQUIPMENT_FEATURE,
            "configuration.view_equipmentasset",
        ):
            raise PermissionDenied
    return bindings


def equipment_periods(user, organization, asset, *, location, inputs, start, end):
    bindings = _authorized_role_bindings(user, organization, asset, inputs, location)
    results = {}
    for role, binding in bindings.items():
        result = scoped_utility_period(
            user,
            organization,
            binding.device,
            binding.measurement.public_id,
            feature=ROLE_OPERATIONS[inputs[role]],
            start=start,
            end=end,
        )
        unit = binding.measurement.metric.canonical_unit
        results[role] = {**result, "unit_code": unit.code, "unit_dimension": unit.dimension}
    return results


def consumption_intensity(consumption, production):
    unit = f"{consumption['unit']}/{production['unit']}"
    if consumption["quantity"] is None or production["quantity"] is None:
        return {"quantity": None, "completeness": "INCOMPLETE_INPUT", "unit": unit}
    denominator = Decimal(production["quantity"])
    if denominator == 0:
        return {"quantity": None, "completeness": "ZERO_PRODUCTION", "unit": unit}
    return {
        "quantity": str(Decimal(consumption["quantity"]) / denominator),
        "completeness": "COMPLETE",
        "unit": unit,
    }


def equipment_energy_efficiency(consumption, production):
    factors = []
    for source in (consumption, production):
        factor = ENERGY_TO_KWH.get(source["unit_code"])
        if source["unit_dimension"] != "energy" or factor is None:
            raise ValueError("Energy efficiency requires Wh, kWh, or MWh inputs.")
        factors.append(factor)
    result = {"unit": "%", "quantity": None, "completeness": "INCOMPLETE_INPUT"}
    if consumption["quantity"] is None or production["quantity"] is None:
        return result
    consumed = Decimal(consumption["quantity"]) * factors[0]
    if consumed == 0:
        return {**result, "completeness": "ZERO_CONSUMPTION"}
    produced = Decimal(production["quantity"]) * factors[1]
    return {**result, "quantity": str(produced / consumed * 100), "completeness": "COMPLETE"}


def _runtime_policy(binding):
    policy = binding.metadata.get("runtime") if isinstance(binding.metadata, dict) else None
    if (
        binding.metric.semantic != MetricSemantic.STATE
        or not isinstance(policy, dict)
        or policy.keys() != {"max_gap_seconds", "running", "standby", "unavailable"}
        or type(policy["max_gap_seconds"]) is not int
        or not 1 <= policy["max_gap_seconds"] <= 86400
    ):
        raise ValueError("Configure a state measurement and runtime policy.")
    states = {}
    for category in ("running", "standby", "unavailable"):
        values = policy[category]
        if (
            not isinstance(values, list)
            or len(values) > 100
            or any(not isinstance(value, str) or not 1 <= len(value) <= 512 for value in values)
            or len(set(values)) != len(values)
            or states.keys() & set(values)
        ):
            raise ValueError("State classifications must be distinct lists of state values.")
        states.update(dict.fromkeys(values, category))
    if "running" not in states.values() or "unavailable" not in states.values():
        raise ValueError("Classify at least one running and one unavailable state.")
    return states, timedelta(seconds=policy["max_gap_seconds"])


def runtime_period(rows, *, start, end, states, max_gap):
    unavailable = {"runtime_seconds": None, "availability_percent": None}
    if not rows:
        return {**unavailable, "completeness": "NO_DATA"}
    if len(rows) > MAX_ROWS:
        return {**unavailable, "completeness": "ROW_LIMIT"}
    if rows[0][0] != start or rows[-1][0] != end:
        return {**unavailable, "completeness": "MISSING_BOUNDARY"}
    if any(quality != QualityCode.GOOD for _, _, quality in rows):
        return {**unavailable, "completeness": "QUALITY"}
    if any(value not in states for _, value, _ in rows):
        return {**unavailable, "completeness": "UNKNOWN_STATE"}

    durations = dict.fromkeys(("running", "standby", "unavailable"), timedelta())
    for earlier, later in zip(rows, rows[1:], strict=False):
        duration = later[0] - earlier[0]
        if not timedelta(0) < duration <= max_gap:
            return {**unavailable, "completeness": "GAP_OR_ORDER"}
        durations[states[earlier[1]]] += duration
    microsecond = timedelta(microseconds=1)
    running = durations["running"] // microsecond
    available = (durations["running"] + durations["standby"]) // microsecond
    return {
        "runtime_seconds": str(Decimal(running) / 1_000_000),
        "availability_percent": str(Decimal(available) * 100 / ((end - start) // microsecond)),
        "completeness": "COMPLETE",
    }


def _trend_buckets(start, end, bucket_hours):
    if type(bucket_hours) is not int or not 1 <= bucket_hours <= 744:
        raise ValueError("Bucket duration must be between 1 and 744 hours.")
    bucket = timedelta(hours=bucket_hours)
    count, remainder = divmod(end - start, bucket)
    if not 1 <= count <= 62 or remainder:
        raise ValueError("Use a whole number of buckets, up to 62.")
    return [(start + bucket * index, start + bucket * (index + 1)) for index in range(count)]


def _runtime_source(user, organization, asset, *, location, role, start, end):
    binding = _authorized_role_bindings(user, organization, asset, [role], location)[role]
    device = binding.device
    if not feature_allows_device(
        user, organization, device, BMS_TELEMETRY, "telemetry.view_statetelemetry"
    ):
        raise PermissionDenied
    if (
        timezone.is_naive(start)
        or timezone.is_naive(end)
        or not timedelta(0) < end - start <= timedelta(days=31)
    ):
        raise ValueError("A bounded interval of at most 31 days is required.")
    states, max_gap = _runtime_policy(binding.measurement)
    rows = list(
        StateTelemetry.objects.filter(
            device=device,
            device_model_metric=binding.measurement,
            observed_tenant_id=organization.tenant.public_id,
            observed_organization_id=organization.public_id,
            observed_site_id=device.site.public_id,
            observed_location_id=device.location.public_id if device.location_id else None,
            observed_at__range=(start, end),
        )
        .order_by("observed_at", "id")
        .values_list("observed_at", "value", "quality")[: MAX_ROWS + 1]
    )
    return binding, rows, states, max_gap


def equipment_runtime(user, organization, asset, *, location, role, start, end):
    binding, rows, states, max_gap = _runtime_source(
        user, organization, asset, location=location, role=role, start=start, end=end
    )
    return {
        "device": binding.device.public_id,
        "metric": binding.measurement.public_id,
        "start": start,
        "end": end,
        **runtime_period(rows, start=start, end=end, states=states, max_gap=max_gap),
    }


def equipment_runtime_trend(user, organization, asset, *, location, role, start, end, bucket_hours):
    """Apply the runtime period calculation independently to each fixed bucket."""
    buckets = _trend_buckets(start, end, bucket_hours)
    binding, rows, states, max_gap = _runtime_source(
        user, organization, asset, location=location, role=role, start=start, end=end
    )
    if len(rows) > MAX_ROWS:
        raise ValueError("Narrow the trend window to at most 5,000 readings.")
    results = []
    for bucket_start, bucket_end in buckets:
        selected = [row for row in rows if bucket_start <= row[0] <= bucket_end]
        results.append(
            {
                "start": bucket_start,
                "end": bucket_end,
                **runtime_period(
                    selected, start=bucket_start, end=bucket_end, states=states, max_gap=max_gap
                ),
            }
        )
    return {
        "device": binding.device.public_id,
        "metric": binding.measurement.public_id,
        "start": start,
        "end": end,
        "buckets": results,
    }


def equipment_ratio_trend(
    user,
    organization,
    asset,
    *,
    location,
    consumption_role,
    production_role,
    start,
    end,
    bucket_hours,
    efficiency,
):
    """Pair consumption and production trend buckets and apply the existing ratio."""
    _trend_buckets(start, end, bucket_hours)
    roles = {consumption_role: "consumption", production_role: "production"}
    bindings = _authorized_role_bindings(user, organization, asset, roles, location)
    series = {}
    for role, operation in roles.items():
        binding = bindings[role]
        result = scoped_utility_period(
            user,
            organization,
            binding.device,
            binding.measurement.public_id,
            feature=ROLE_OPERATIONS[operation],
            start=start,
            end=end,
            bucket_hours=bucket_hours,
        )
        unit = binding.measurement.metric.canonical_unit
        series[role] = {
            **result,
            "unit_code": unit.code,
            "unit_dimension": unit.dimension,
        }
    calculate = equipment_energy_efficiency if efficiency else consumption_intensity
    consumption, production = series[consumption_role], series[production_role]
    buckets, unit = [], None
    for used, made in zip(consumption["buckets"], production["buckets"], strict=True):
        ratio = calculate(
            {**used, **{key: consumption[key] for key in ("unit", "unit_code", "unit_dimension")}},
            {**made, **{key: production[key] for key in ("unit", "unit_code", "unit_dimension")}},
        )
        unit = ratio["unit"]
        buckets.append(
            {
                "start": used["start"],
                "end": used["end"],
                "quantity": ratio["quantity"],
                "completeness": ratio["completeness"],
            }
        )
    return {"unit": unit, "start": start, "end": end, "buckets": buckets, "sources": series}
