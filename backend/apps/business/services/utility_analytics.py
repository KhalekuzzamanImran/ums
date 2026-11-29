from bisect import bisect_left, bisect_right
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from apps.business.services.counters import (
    CounterSample,
    MeasurementPeriod,
    counter_period,
    finite_decimal,
    rollover_limits,
)
from apps.capabilities.effective import feature_allows_device
from apps.metrics.models import DeviceModelMetric, MetricSemantic, MetricValueType
from apps.telemetry.models import NumericTelemetry, QualityCode
from django.core.exceptions import PermissionDenied
from django.utils import timezone

UTILITY_CONSUMPTION = "utility.consumption"
UTILITY_PEAK_DEMAND = "utility.peak_demand"
UTILITY_INTERVAL_DEMAND = "utility.interval_demand"
UTILITY_PRODUCTION = "utility.production"
READ_NUMERIC_HISTORY = "telemetry.view_numerictelemetry"
MAX_ROWS = 5000
ENERGY_TO_KWH = {"wh": Decimal("0.001"), "kwh": Decimal(1), "mwh": Decimal(1000)}
UTC_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _seconds(policy, field):
    value = policy.get(field)
    if type(value) is not int or not 1 <= value <= 86400:
        raise ValueError(f"{field} must be an integer between 1 and 86,400.")
    return timedelta(seconds=value)


def _valid_readings(samples):
    values = []
    for sample in samples:
        if sample.quality != QualityCode.GOOD:
            return MeasurementPeriod(None, "QUALITY")
        try:
            values.append(finite_decimal(sample.value))
        except ValueError:
            return MeasurementPeriod(None, "OUT_OF_RANGE")
    return values


def _increment_values(samples, *, start, end, interval):
    count, remainder = divmod(end - start, interval)
    if count < 1 or remainder:
        return MeasurementPeriod(None, "UNALIGNED_INTERVAL")
    if count > MAX_ROWS:
        return MeasurementPeriod(None, "ROW_LIMIT")
    if not samples:
        return MeasurementPeriod(None, "NO_DATA")
    if len(samples) != count or any(
        sample.observed_at != start + interval * index
        for index, sample in enumerate(samples, start=1)
    ):
        return MeasurementPeriod(None, "GAP_OR_ORDER")
    values = _valid_readings(samples)
    if isinstance(values, MeasurementPeriod):
        return values
    if any(value < 0 for value in values):
        return MeasurementPeriod(None, "OUT_OF_RANGE")
    return values


def incremental_period(samples, *, start, end, interval):
    """Sum increments labeled with the end timestamp of each complete interval."""
    values = _increment_values(samples, start=start, end=end, interval=interval)
    if isinstance(values, MeasurementPeriod):
        return values
    return MeasurementPeriod(sum(values, Decimal(0)), "COMPLETE")


def interval_demand_period(samples, *, start, end, interval, energy_to_kwh):
    """Find the maximum interval-average kW from aligned energy increments."""
    if (start - UTC_EPOCH) % interval:
        return MeasurementPeriod(None, "UNALIGNED_INTERVAL")
    values = _increment_values(samples, start=start, end=end, interval=interval)
    if isinstance(values, MeasurementPeriod):
        return values
    seconds = Decimal(interval.days * 86400 + interval.seconds)
    return MeasurementPeriod(max(values) * energy_to_kwh * 3600 / seconds, "COMPLETE")


def peak_demand_period(samples, *, start, end, max_gap):
    """Return the highest recorded demand sample for a complete bounded window."""
    if not samples:
        return MeasurementPeriod(None, "NO_DATA")
    if samples[0].observed_at != start or samples[-1].observed_at != end:
        return MeasurementPeriod(None, "MISSING_BOUNDARY")
    if any(
        not timedelta(0) < later.observed_at - earlier.observed_at <= max_gap
        for earlier, later in zip(samples, samples[1:], strict=False)
    ):
        return MeasurementPeriod(None, "GAP_OR_ORDER")
    values = _valid_readings(samples)
    if isinstance(values, MeasurementPeriod):
        return values
    return MeasurementPeriod(max(values), "COMPLETE")


def _counter(samples, *, start, end, policy):
    return counter_period(
        samples,
        start=start,
        end=end,
        max_gap=_seconds(policy, "max_gap_seconds"),
        modulus=policy.get("modulus"),
        wrap_band=policy.get("wrap_band"),
    )


def _incremental(samples, *, start, end, policy):
    return incremental_period(
        samples, start=start, end=end, interval=_seconds(policy, "interval_seconds")
    )


def _peak_demand(samples, *, start, end, policy):
    return peak_demand_period(
        samples, start=start, end=end, max_gap=_seconds(policy, "max_gap_seconds")
    )


def _interval_demand(samples, *, start, end, policy):
    return interval_demand_period(
        samples,
        start=start,
        end=end,
        interval=_seconds(policy, "interval_seconds"),
        energy_to_kwh=policy["energy_to_kwh"],
    )


MEASUREMENT_POLICIES = {
    (UTILITY_CONSUMPTION, MetricSemantic.COUNTER): (
        "counter",
        {"max_gap_seconds", "modulus", "wrap_band"},
        _counter,
    ),
    (UTILITY_CONSUMPTION, MetricSemantic.INCREMENTAL): (
        "incremental",
        {"interval_seconds"},
        _incremental,
    ),
    (UTILITY_PEAK_DEMAND, MetricSemantic.GAUGE): ("peak_demand", {"max_gap_seconds"}, _peak_demand),
}


def measurement_policy(binding, feature):
    metadata = binding.metadata if isinstance(binding.metadata, dict) else {}
    role = metadata.get("utility_role", "consumption")
    if feature != UTILITY_PEAK_DEMAND and role not in ("consumption", "production"):
        raise ValueError("The measurement has an unsupported utility role.")
    production = role == "production"
    if feature in {UTILITY_CONSUMPTION, UTILITY_PRODUCTION} and (
        production != (feature == UTILITY_PRODUCTION)
    ):
        raise ValueError("The measurement role does not match this calculation.")
    if feature == UTILITY_INTERVAL_DEMAND:
        policy = metadata.get("interval_demand")
        increments = metadata.get("incremental")
        unit = binding.metric.canonical_unit
        if (
            binding.metric.semantic != MetricSemantic.INCREMENTAL
            or production
            or unit is None
            or unit.dimension != "energy"
            or unit.code not in ENERGY_TO_KWH
        ):
            raise ValueError("Interval demand requires a supported interval energy input.")
        if (
            not isinstance(policy, dict)
            or policy.keys() != {"interval_seconds"}
            or not isinstance(increments, dict)
            or _seconds(increments, "interval_seconds") != _seconds(policy, "interval_seconds")
        ):
            raise ValueError("Demand and energy measurement intervals must match.")
        return _interval_demand, {**policy, "energy_to_kwh": ENERGY_TO_KWH[unit.code]}, True

    operation = UTILITY_CONSUMPTION if feature == UTILITY_PRODUCTION else feature
    key = (operation, binding.metric.semantic)
    if key not in MEASUREMENT_POLICIES:
        raise ValueError("The measurement semantic cannot be used for this calculation.")
    name, fields, calculate = MEASUREMENT_POLICIES[key]
    policy = metadata.get(name)
    if not isinstance(policy, dict) or policy.keys() - fields:
        raise ValueError(f"The measurement needs a configured {name} policy.")
    _seconds(policy, "interval_seconds" if name == "incremental" else "max_gap_seconds")
    if name == "counter":
        rollover_limits(policy.get("modulus"), policy.get("wrap_band"))
    return calculate, policy, name == "incremental"


def utility_trend_buckets(samples, *, start, end, bucket, calculate, policy, right_edge):
    """Slice one ordered series, sharing boundary counters but not interval increments."""
    if bucket <= timedelta(0):
        raise ValueError("Bucket duration must be positive.")
    count, remainder = divmod(end - start, bucket)
    if not 1 <= count <= 62 or remainder:
        raise ValueError("Use a whole number of buckets, up to 62.")
    timestamps = [sample.observed_at for sample in samples]
    locate_start = bisect_right if right_edge else bisect_left
    results = []
    for index in range(count):
        bucket_start = start + bucket * index
        bucket_end = bucket_start + bucket
        result = calculate(
            samples[locate_start(timestamps, bucket_start) : bisect_right(timestamps, bucket_end)],
            start=bucket_start,
            end=bucket_end,
            policy=policy,
        )
        results.append(_period_value(result, start=bucket_start, end=bucket_end))
    return results


def _period_value(result, *, start, end):
    return {
        "start": start,
        "end": end,
        "quantity": str(result.quantity) if result.quantity is not None else None,
        "completeness": result.reason,
        "rollovers": result.rollovers,
    }


def scoped_utility_period(
    user, organization, device, metric_id, *, feature, start, end, bucket_hours=None
):
    if not feature_allows_device(user, organization, device, feature, READ_NUMERIC_HISTORY):
        raise PermissionDenied
    if (
        timezone.is_naive(start)
        or timezone.is_naive(end)
        or not timedelta(0) < end - start <= timedelta(days=31)
    ):
        raise ValueError("A bounded interval of at most 31 days is required.")
    binding = (
        DeviceModelMetric.objects.filter(
            device_model_id=device.device_model_id,
            public_id=metric_id,
            is_active=True,
            metric__is_active=True,
            metric__value_type=MetricValueType.NUMERIC,
            metric__canonical_unit__is_active=True,
        )
        .select_related("metric__canonical_unit")
        .first()
    )
    if binding is None:
        raise ValueError("An active numeric measurement with an engineering unit is required.")
    calculate, policy, right_edge = measurement_policy(binding, feature)
    observations = NumericTelemetry.objects.filter(
        device=device,
        device_model_metric=binding,
        observed_tenant_id=organization.tenant.public_id,
        observed_organization_id=organization.public_id,
        observed_site_id=device.site.public_id,
        observed_location_id=device.location.public_id if device.location_id else None,
        observed_at__lte=end,
        **{"observed_at__gt" if right_edge else "observed_at__gte": start},
    )
    rows = list(
        observations.order_by("observed_at", "id").values_list("observed_at", "value", "quality")[
            : MAX_ROWS + 1
        ]
    )
    summary = {
        "device": device.public_id,
        "metric": binding.public_id,
        "unit": "kW"
        if feature == UTILITY_INTERVAL_DEMAND
        else binding.metric.canonical_unit.symbol,
    }
    if bucket_hours is not None:
        if feature not in {UTILITY_CONSUMPTION, UTILITY_PRODUCTION}:
            raise ValueError("Trends require consumption or production.")
        if type(bucket_hours) is not int or not 1 <= bucket_hours <= 744:
            raise ValueError("Bucket duration must be between 1 and 744 hours.")
        if len(rows) > MAX_ROWS:
            raise ValueError("Narrow the trend window to at most 5,000 readings.")
        return {
            **summary,
            "method": "interval_increment" if right_edge else "cumulative_counter",
            "buckets": utility_trend_buckets(
                [CounterSample(*row) for row in rows],
                start=start,
                end=end,
                bucket=timedelta(hours=bucket_hours),
                calculate=calculate,
                policy=policy,
                right_edge=right_edge,
            ),
        }
    result = (
        MeasurementPeriod(None, "ROW_LIMIT")
        if len(rows) > MAX_ROWS
        else calculate([CounterSample(*row) for row in rows], start=start, end=end, policy=policy)
    )
    return {**summary, **_period_value(result, start=start, end=end)}
