from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from apps.business.services.counters import CounterSample, MeasurementPeriod, counter_period
from apps.business.services.utility_analytics import (
    UTILITY_INTERVAL_DEMAND,
    incremental_period,
    interval_demand_period,
    measurement_policy,
    peak_demand_period,
    utility_trend_buckets,
)
from apps.workspace.templates import utility_workspace

START = datetime(2026, 1, 1, tzinfo=UTC)
INTERVAL = timedelta(minutes=5)
END = START + 2 * INTERVAL


def test_increments_sum_complete_right_edge_intervals():
    samples = [
        CounterSample(START + INTERVAL, Decimal("1.25"), "GOOD"),
        CounterSample(END, Decimal("2.5"), "GOOD"),
    ]
    assert incremental_period(
        samples, start=START, end=END, interval=INTERVAL
    ) == MeasurementPeriod(Decimal("3.75"), "COMPLETE")
    assert (
        incremental_period(samples[1:], start=START, end=END, interval=INTERVAL).reason
        == "GAP_OR_ORDER"
    )
    assert (
        incremental_period([samples[0], samples[0]], start=START, end=END, interval=INTERVAL).reason
        == "GAP_OR_ORDER"
    )
    assert (
        incremental_period(
            samples, start=START, end=END + timedelta(seconds=1), interval=INTERVAL
        ).reason
        == "UNALIGNED_INTERVAL"
    )


def test_peak_requires_good_samples_and_window_coverage():
    samples = [
        CounterSample(START, Decimal("25"), "GOOD"),
        CounterSample(START + INTERVAL, Decimal("31"), "GOOD"),
        CounterSample(END, Decimal("18"), "GOOD"),
    ]
    assert peak_demand_period(samples, start=START, end=END, max_gap=INTERVAL) == MeasurementPeriod(
        Decimal("31"), "COMPLETE"
    )
    assert (
        peak_demand_period(samples[1:], start=START, end=END, max_gap=INTERVAL).reason
        == "MISSING_BOUNDARY"
    )
    assert (
        peak_demand_period(samples[::2], start=START, end=END, max_gap=INTERVAL).reason
        == "GAP_OR_ORDER"
    )
    samples[1] = CounterSample(START + INTERVAL, Decimal("80"), "BAD")
    assert peak_demand_period(samples, start=START, end=END, max_gap=INTERVAL) == MeasurementPeriod(
        None, "QUALITY"
    )


def test_utility_template_only_publishes_supported_bound_handlers():
    binding = {
        "code": "electricity_peak",
        "label": "Electricity peak",
        "kind": "peak_demand",
        "device": str(uuid4()),
        "metric": str(uuid4()),
    }
    definition = utility_workspace({"label": "Utility overview", "measurements": [binding]})
    assert [item["feature"] for item in definition["navigation"]] == ["utility.peak_demand"]
    assert definition["dashboards"][0]["widgets"][0]["metric"] == binding["metric"]
    with pytest.raises(ValueError, match="widget bindings"):
        utility_workspace(
            {"label": "Utility overview", "measurements": [{**binding, "kind": "sql"}]}
        )


def test_interval_demand_uses_aligned_energy_intervals():
    samples = [
        CounterSample(START + INTERVAL, Decimal("1000"), "GOOD"),
        CounterSample(END, Decimal("1500"), "GOOD"),
    ]
    options = {"start": START, "end": END, "interval": INTERVAL, "energy_to_kwh": Decimal("0.001")}
    assert interval_demand_period(samples, **options) == MeasurementPeriod(Decimal(18), "COMPLETE")
    assert interval_demand_period(samples[1:], **options).reason == "GAP_OR_ORDER"
    assert (
        interval_demand_period(samples, **{**options, "start": START + timedelta(seconds=1)}).reason
        == "UNALIGNED_INTERVAL"
    )


def test_interval_demand_rejects_non_energy_units_and_mismatched_cadence():
    unit = SimpleNamespace(code="m3", dimension="volume")
    binding = SimpleNamespace(
        metric=SimpleNamespace(semantic="INCREMENTAL", canonical_unit=unit),
        metadata={
            "incremental": {"interval_seconds": 300},
            "interval_demand": {"interval_seconds": 900},
        },
    )
    with pytest.raises(ValueError, match="energy input"):
        measurement_policy(binding, UTILITY_INTERVAL_DEMAND)
    unit.code, unit.dimension = "kwh", "energy"
    with pytest.raises(ValueError, match="intervals must match"):
        measurement_policy(binding, UTILITY_INTERVAL_DEMAND)


def test_trend_buckets_share_counter_boundaries_without_repeating_increments():
    def increments(samples, *, start, end, policy):
        return incremental_period(samples, start=start, end=end, interval=policy["interval"])

    samples = [
        CounterSample(START, Decimal(100), "GOOD"),
        CounterSample(START + INTERVAL, Decimal(2), "GOOD"),
        CounterSample(END, Decimal(3), "GOOD"),
    ]
    args = dict(
        start=START,
        end=END,
        bucket=INTERVAL,
        calculate=increments,
        policy={"interval": INTERVAL},
        right_edge=True,
    )
    buckets = utility_trend_buckets(samples, **args)
    assert [row["quantity"] for row in buckets] == ["2", "3"]
    assert utility_trend_buckets(samples[:2], **args)[1]["completeness"] == "NO_DATA"
    with pytest.raises(ValueError, match="whole number"):
        utility_trend_buckets(samples, **{**args, "end": END + timedelta(seconds=1)})


def test_counter_trend_uses_the_reading_on_both_sides_of_a_bucket_boundary():
    def counter(samples, *, start, end, policy):
        return counter_period(samples, start=start, end=end, max_gap=policy["interval"])

    samples = [
        CounterSample(START, Decimal(0), "GOOD"),
        CounterSample(START + INTERVAL, Decimal(2), "GOOD"),
        CounterSample(END, Decimal(7), "GOOD"),
    ]
    buckets = utility_trend_buckets(
        samples,
        start=START,
        end=END,
        bucket=INTERVAL,
        calculate=counter,
        policy={"interval": INTERVAL},
        right_edge=False,
    )
    assert [row["quantity"] for row in buckets] == ["2", "5"]
