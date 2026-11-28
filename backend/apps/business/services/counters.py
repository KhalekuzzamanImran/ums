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
class MeasurementPeriod:
    quantity: Decimal | None
    reason: str
    rollovers: int = 0


def finite_decimal(value):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Counter values must be finite decimals.") from exc
    if not number.is_finite() or abs(number.adjusted()) > 300:
        raise ValueError("Counter values must be finite decimals.")
    return number


def rollover_limits(modulus, wrap_band):
    if modulus is not None:
        modulus, wrap_band = finite_decimal(modulus), finite_decimal(wrap_band)
        if not 0 < wrap_band < modulus / 2:
            raise ValueError("Invalid rollover modulus or boundary band.")
    elif wrap_band is not None:
        raise ValueError("A rollover boundary band requires a modulus.")
    return modulus, wrap_band


def counter_period(samples, *, start, end, max_gap, multiplier=1, modulus=None, wrap_band=None):
    """Compute a complete cumulative interval using explicitly configured wrap limits."""
    multiplier = finite_decimal(multiplier)
    if (
        timezone.is_naive(start)
        or timezone.is_naive(end)
        or start >= end
        or not isinstance(max_gap, timedelta)
        or max_gap <= timedelta(0)
        or multiplier <= 0
    ):
        raise ValueError("Invalid counter interval settings.")
    modulus, wrap_band = rollover_limits(modulus, wrap_band)
    if not samples:
        return MeasurementPeriod(None, "NO_DATA")
    if samples[0].observed_at != start or samples[-1].observed_at != end:
        return MeasurementPeriod(None, "MISSING_BOUNDARY")
    total = Decimal(0)
    rollovers = 0
    previous_at = previous = None
    for sample in samples:
        if sample.quality != "GOOD":
            return MeasurementPeriod(None, "QUALITY")
        try:
            value = finite_decimal(sample.value)
        except ValueError:
            return MeasurementPeriod(None, "OUT_OF_RANGE")
        if value < 0 or (modulus is not None and value >= modulus):
            return MeasurementPeriod(None, "OUT_OF_RANGE")
        if timezone.is_naive(sample.observed_at):
            return MeasurementPeriod(None, "TIMESTAMP")
        if previous_at is not None:
            gap = sample.observed_at - previous_at
            if not timedelta(0) < gap <= max_gap:
                return MeasurementPeriod(None, "GAP_OR_ORDER")
            delta = value - previous
            if delta < 0:
                if modulus is None or previous < modulus - wrap_band or value > wrap_band:
                    return MeasurementPeriod(None, "RESET_OR_UNCERTAIN_ROLLOVER")
                delta += modulus
                rollovers += 1
            total += delta
        previous_at, previous = sample.observed_at, value
    return MeasurementPeriod(total * multiplier, "COMPLETE", rollovers)
