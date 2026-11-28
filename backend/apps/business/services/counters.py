from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.utils import timezone


@dataclass(frozen=True)
class CounterSample:
    observed_at: datetime
    value: Decimal
    quality: str


@dataclass(frozen=True)
class CounterPeriod:
    quantity: Decimal | None
    reason: str
    rollovers: int = 0


def _decimal(value):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Counter values must be finite decimals.") from exc
    if not number.is_finite():
        raise ValueError("Counter values must be finite decimals.")
    return number


def counter_period(samples, *, start, end, max_gap, multiplier=1, modulus=None, wrap_band=None):
    """Compute a complete cumulative interval using explicitly configured wrap limits."""
    multiplier = _decimal(multiplier)
    if (
        timezone.is_naive(start)
        or timezone.is_naive(end)
        or start >= end
        or not isinstance(max_gap, timedelta)
        or max_gap <= timedelta(0)
        or multiplier <= 0
    ):
        raise ValueError("Invalid counter interval settings.")
    if modulus is not None:
        modulus, wrap_band = _decimal(modulus), _decimal(wrap_band)
        if not 0 < wrap_band < modulus / 2:
            raise ValueError("Invalid rollover modulus or boundary band.")
    elif wrap_band is not None:
        raise ValueError("A rollover boundary band requires a modulus.")
    if not samples:
        return CounterPeriod(None, "NO_DATA")
    if samples[0].observed_at != start or samples[-1].observed_at != end:
        return CounterPeriod(None, "MISSING_BOUNDARY")
    total = Decimal(0)
    rollovers = 0
    previous_at = previous = None
    for sample in samples:
        if sample.quality != "GOOD":
            return CounterPeriod(None, "QUALITY")
        value = _decimal(sample.value)
        if value < 0 or (modulus is not None and value >= modulus):
            return CounterPeriod(None, "OUT_OF_RANGE")
        if timezone.is_naive(sample.observed_at):
            return CounterPeriod(None, "TIMESTAMP")
        if previous_at is not None:
            gap = sample.observed_at - previous_at
            if not timedelta(0) < gap <= max_gap:
                return CounterPeriod(None, "GAP_OR_ORDER")
            delta = value - previous
            if delta < 0:
                if modulus is None or previous < modulus - wrap_band or value > wrap_band:
                    return CounterPeriod(None, "RESET_OR_UNCERTAIN_ROLLOVER")
                delta += modulus
                rollovers += 1
            total += delta
        previous_at, previous = sample.observed_at, value
    return CounterPeriod(total * multiplier, "COMPLETE", rollovers)


def scoped_counter_period(
    user,
    organization,
    device,
    metric_id,
    *,
    start,
    end,
    max_gap,
    multiplier=1,
    modulus=None,
    wrap_band=None,
):
    from apps.capabilities.effective import feature_allows_device
    from apps.metrics.models import DeviceModelMetric, MetricSemantic, MetricValueType
    from apps.telemetry.models import NumericTelemetry
    from django.core.exceptions import PermissionDenied

    if not feature_allows_device(
        user, organization, device, "utility.consumption", "telemetry.view_numerictelemetry"
    ):
        raise PermissionDenied
    if (
        timezone.is_naive(start)
        or timezone.is_naive(end)
        or not timedelta(0) < end - start <= timedelta(days=31)
    ):
        raise ValueError("Counter history requires a bounded interval of at most 31 days.")
    binding = DeviceModelMetric.objects.filter(
        device_model_id=device.device_model_id,
        public_id=metric_id,
        is_active=True,
        metric__is_active=True,
        metric__semantic=MetricSemantic.COUNTER,
        metric__value_type=MetricValueType.NUMERIC,
    ).first()
    if binding is None:
        raise ValueError("An active cumulative measurement is required.")
    rows = list(
        NumericTelemetry.objects.filter(
            device=device,
            device_model_metric=binding,
            observed_tenant_id=organization.tenant.public_id,
            observed_organization_id=organization.public_id,
            observed_site_id=device.site.public_id,
            observed_location_id=device.location.public_id if device.location_id else None,
            observed_at__gte=start,
            observed_at__lte=end,
        )
        .order_by("observed_at", "pk")
        .values_list("observed_at", "value", "quality")[:5001]
    )
    if len(rows) > 5000:
        return CounterPeriod(None, "ROW_LIMIT")
    return counter_period(
        [CounterSample(*row) for row in rows],
        start=start,
        end=end,
        max_gap=max_gap,
        multiplier=multiplier,
        modulus=modulus,
        wrap_band=wrap_band,
    )
