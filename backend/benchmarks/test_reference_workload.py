"""Gate 4 reference-workload benchmark (opt-in; outside the regression of record).

Reference workload: 500 devices x 80 measurements every 30 s = 40,000
observations per sweep (~1,333 observations/s, ~115.2 million per day).

The benchmark onboards a synthetic tenant through the normal onboarding
service, then drives the production ingestion service
(`TelemetryIngestionService.ingest`, one call per device poll, exactly as the
polling collector does) from concurrent threads with their own database
connections. It then measures latest and historical reads, dashboard widget
reads through the primary API router, idempotent replay and table/index growth.

Endpoints use TEST-NET addresses and no collection schedule is activated, so
nothing ever contacts equipment.

Run with `.\\scripts\\qualify_common_ums.ps1 -Stage performance`. Tunables:
UMS_BENCH_DEVICES (500), UMS_BENCH_MEASUREMENTS (80), UMS_BENCH_SWEEPS (10),
UMS_BENCH_WORKERS (8), UMS_BENCH_QUERY_REPEATS (30),
UMS_BENCH_HISTORY_DEVICES (10), UMS_BENCH_HISTORY_DAYS (7),
UMS_BENCH_STORAGE (timescale | postgres), UMS_BENCH_MODE (processes | threads).
Results are printed and written to /qualification/benchmark.json.
"""

import json
import os
import platform
import resource
import statistics
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from multiprocessing import get_context
from pathlib import Path

import pytest
from apps.devices.models import Device, DeviceEndpoint
from apps.telemetry.envelopes import TelemetryEnvelope
from apps.telemetry.models import IngestionBatch, NumericTelemetry
from apps.telemetry.services.ingestion import TelemetryIngestionService
from apps.users.models import User
from apps.workspace.template_catalog import SCHEMA as WORKSPACE_SCHEMA
from django.core.management import call_command
from django.db import connection, connections
from rest_framework.test import APIClient
from tests.test_customer_scenarios import CATALOG, ONBOARDING, Platform

pytestmark = [pytest.mark.postgres, pytest.mark.django_db(transaction=True)]

DEVICES = int(os.environ.get("UMS_BENCH_DEVICES", "500"))
MEASUREMENTS = int(os.environ.get("UMS_BENCH_MEASUREMENTS", "80"))
SWEEPS = int(os.environ.get("UMS_BENCH_SWEEPS", "10"))
WORKERS = int(os.environ.get("UMS_BENCH_WORKERS", "8"))
REPEATS = int(os.environ.get("UMS_BENCH_QUERY_REPEATS", "30"))
HISTORY_DEVICES = min(DEVICES, int(os.environ.get("UMS_BENCH_HISTORY_DEVICES", "10")))
HISTORY_DAYS = int(os.environ.get("UMS_BENCH_HISTORY_DAYS", "7"))
STORAGE = os.environ.get("UMS_BENCH_STORAGE", "timescale")
MODE = os.environ.get("UMS_BENCH_MODE", "processes")
INTERVAL = timedelta(seconds=30)
REFERENCE_RATE = 500 * 80 / 30


def _manifest():
    metrics = [
        {
            "code": f"bench_m{index:03d}",
            "name": f"Measurement {index}",
            "semantic": "INCREMENTAL" if index == 0 else "GAUGE",
            "value_type": "NUMERIC",
            "unit": "kwh",
        }
        for index in range(MEASUREMENTS)
    ]
    measurements = [
        {
            "ref": f"m{index:03d}",
            "device_model": "@model",
            "metric": metric["code"],
            "metadata": (
                {"utility_role": "consumption", "incremental": {"interval_seconds": 30}}
                if index == 0
                else {}
            ),
        }
        for index, metric in enumerate(metrics)
    ]
    return {
        "schema": ONBOARDING,
        "tenant": {"code": "bench-utility", "name": "Benchmark utility"},
        "organization": {"code": "BENCH", "name": "Benchmark"},
        "hierarchy": {
            "units": [{"ref": "concern", "type": "CONCERN", "code": "C", "name": "Concern"}],
            "sites": [{"ref": "site", "code": "S1", "name": "Site", "concern": "@concern"}],
        },
        "catalog": {
            "units": [{"code": "kwh", "name": "Kilowatt-hour", "symbol": "kWh"}],
            "device_types": [{"ref": "type", "code": "BMETER", "name": "Meter"}],
            "manufacturers": [{"ref": "maker", "code": "BENCH", "name": "Synthetic"}],
            "device_models": [
                {
                    "ref": "model",
                    "manufacturer": "@maker",
                    "device_type": "@type",
                    "model_number": "BM-80",
                    "name": "Synthetic 80-point meter",
                }
            ],
            "metrics": metrics,
            "measurements": measurements,
        },
        # The general dashboard template navigates under the BMS telemetry feature.
        "capabilities": {
            "modules": ["bms", "utility"],
            "features": sorted(CATALOG["bms"] + CATALOG["utility"]),
        },
        "roles": [
            {
                "ref": "analyst",
                "code": "ANALYST",
                "name": "Analyst",
                "permissions": [
                    "telemetry.view_numerictelemetry",
                    "telemetry.view_latestnumerictelemetry",
                ],
            }
        ],
        "users": [{"ref": "reader", "email": "reader@bench.test", "create": True}],
        "memberships": [{"user": "@reader", "role": "@analyst"}],
        "devices": [
            {
                "ref": f"d{index:04d}",
                "code": f"D{index:04d}",
                "name": f"Meter {index}",
                "site": "@site",
                "model": "@model",
            }
            for index in range(DEVICES)
        ],
        "workspace": {
            "schema": WORKSPACE_SCHEMA,
            "instances": [
                {
                    "template": "general",
                    "version": 1,
                    "code": "overview",
                    "label": "Overview",
                    "widgets": [
                        {
                            "group": "device",
                            "code": "d0_energy",
                            "label": "Meter 0 energy",
                            "kind": "consumption",
                            "device": "@d0000",
                            "metric": "@m000",
                        }
                    ],
                }
            ],
        },
    }


def _percentiles(samples):
    ordered = sorted(samples)
    if len(ordered) < 2:
        return {"count": len(ordered), "p50_ms": ordered[0] * 1000 if ordered else None}
    cuts = statistics.quantiles(ordered, n=100, method="inclusive")
    return {
        "count": len(ordered),
        "p50_ms": round(cuts[49] * 1000, 2),
        "p95_ms": round(cuts[94] * 1000, 2),
        "p99_ms": round(cuts[98] * 1000, 2),
        "max_ms": round(ordered[-1] * 1000, 2),
    }


def _poll(job):
    """One device poll's ingestion, timed from service entry to acknowledgment."""
    device_id, endpoint_id, metric_ids, tenant_id, at, value = job
    envelopes = [
        TelemetryEnvelope.numeric(
            device_id=device_id,
            device_model_metric_id=metric_id,
            observed_at=at,
            value=value + index,
            source_protocol="MODBUS_TCP",
        )
        for index, metric_id in enumerate(metric_ids)
    ]
    started = time.perf_counter()
    try:
        result = TelemetryIngestionService.ingest(
            envelopes, "MODBUS_TCP", tenant_id=tenant_id, endpoint_id=endpoint_id
        )
        return time.perf_counter() - started, result.inserted, result.duplicates, None
    except Exception as exc:  # recorded, never hidden
        return time.perf_counter() - started, 0, 0, type(exc).__name__
    finally:
        if MODE == "threads":
            connections.close_all()


def _sweep(devices, tenant_id, at, value):
    """Ingest one sweep: one service call per device, as the polling collector does.

    `processes` (default) mirrors prefork collector workers: separate interpreters,
    each with one persistent connection. `threads` shares one interpreter and opens
    a connection per poll, a conservative lower bound.
    """
    jobs = [(*entry, tenant_id, at, value) for entry in devices]
    started = time.perf_counter()
    if MODE == "threads":
        with ThreadPoolExecutor(max_workers=WORKERS) as executor:
            outcomes = list(executor.map(_poll, jobs))
    else:
        connections.close_all()  # children must not inherit the parent's socket
        with ProcessPoolExecutor(WORKERS, mp_context=get_context("fork")) as executor:
            outcomes = list(executor.map(_poll, jobs, chunksize=1))
    return time.perf_counter() - started, outcomes


def _relation_sizes():
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT coalesce(sum(hypertable_size(format('%%I.%%I', hypertable_schema,
                       hypertable_name)::regclass)), 0)
            FROM timescaledb_information.hypertables WHERE hypertable_name = %s
            """
            if STORAGE == "timescale"
            else "SELECT pg_total_relation_size(%s::regclass)",
            ["telemetry_numeric"],
        )
        total = int(cursor.fetchone()[0])
        cursor.execute("SELECT pg_database_size(current_database())")
        database = int(cursor.fetchone()[0])
    return {"telemetry_numeric_total_bytes": total, "database_bytes": database}


def _backfill_history(devices, metric_id, ownership, end):
    """Server-side history for a bounded device subset, one INCREMENTAL measurement."""
    batch = IngestionBatch.objects.create(source_protocol="MODBUS_TCP")
    start = end - timedelta(days=HISTORY_DAYS)
    started = time.perf_counter()
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO telemetry_numeric (observed_at, device_id, device_model_metric_id,
                value, quality, source_protocol, event_key, ingestion_batch_id,
                observed_tenant_id, observed_organization_id, observed_site_id,
                observed_location_id)
            SELECT ts, d, %s, 1.0, 'GOOD', 'MODBUS_TCP',
                   md5('hist|' || d || '|' || ts::text), %s, %s, %s, %s, NULL
            FROM unnest(%s::bigint[]) AS d,
                 generate_series(%s::timestamptz, %s::timestamptz, interval '30 seconds') AS ts
            """,
            [
                metric_id,
                batch.pk,
                ownership["observed_tenant_id"],
                ownership["observed_organization_id"],
                ownership["observed_site_id"],
                devices,
                start,
                end - INTERVAL,
            ],
        )
        rows = cursor.rowcount
    return {"rows": rows, "seconds": round(time.perf_counter() - started, 2)}


def _timed_get(client, path, params, headers, repeats):
    samples, statuses = [], set()
    for _ in range(repeats):
        started = time.perf_counter()
        response = client.get(path, params, **headers)
        samples.append(time.perf_counter() - started)
        statuses.add(response.status_code)
    return {**_percentiles(samples), "statuses": sorted(statuses)}


def test_reference_workload(settings):
    settings.DEBUG = False
    if STORAGE == "timescale":
        assert connection.settings_dict["NAME"] == "test_common_ums_qualification"
        call_command("configure_timescale")
    platform_ = Platform(settings)
    report = {
        "parameters": {
            "devices": DEVICES,
            "measurements": MEASUREMENTS,
            "sweeps": SWEEPS,
            "workers": WORKERS,
            "mode": MODE,
            "query_repeats": REPEATS,
            "history_devices": HISTORY_DEVICES,
            "history_days": HISTORY_DAYS,
            "storage": STORAGE,
            "observations_per_sweep": DEVICES * MEASUREMENTS,
            "reference_rate_per_second": round(REFERENCE_RATE, 1),
        },
        "host": {
            "machine": platform.machine(),
            "cpus_visible": os.cpu_count(),
            "python": platform.python_version(),
        },
    }

    manifest = _manifest()
    started = time.perf_counter()
    result = platform_.onboard(manifest, ["bms", "utility"], devices=DEVICES)
    report["onboarding_seconds"] = round(time.perf_counter() - started, 2)
    tenant_id = result["tenant"]
    devices = list(
        Device.objects.filter(organization__public_id=result["organization"]).order_by("code")
    )
    assert len(devices) == DEVICES
    metric_ids = list(
        devices[0].device_model.model_metrics.order_by("metric__code").values_list("pk", flat=True)
    )
    assert len(metric_ids) == MEASUREMENTS
    # Benchmark fixture: active endpoints on TEST-NET addresses with no schedule.
    endpoints = DeviceEndpoint.objects.bulk_create(
        DeviceEndpoint(
            device=device,
            protocol="MODBUS_TCP",
            address=f"192.0.2.{index % 250 + 1}",
            port=10000 + index,
            is_primary=True,
            is_active=True,
        )
        for index, device in enumerate(devices)
    )
    work = [(e.device_id, e.pk, metric_ids) for e in endpoints]

    base = datetime.now(UTC).replace(microsecond=0) - INTERVAL * (SWEEPS + 2)
    cpu_before = os.times()
    sweeps, calls, errors, inserted = [], [], {}, 0
    for number in range(SWEEPS):
        seconds, outcomes = _sweep(work, tenant_id, base + INTERVAL * number, float(number))
        sweeps.append(seconds)
        for latency, rows, _, error in outcomes:
            calls.append(latency)
            inserted += rows
            if error:
                errors[error] = errors.get(error, 0) + 1
    cpu_after = os.times()
    total_seconds = sum(sweeps)
    report["sustained_ingestion"] = {
        "sweep_seconds": [round(value, 3) for value in sweeps],
        "sweeps_within_interval": sum(value <= INTERVAL.total_seconds() for value in sweeps),
        "observations_inserted": inserted,
        "observations_per_second": round(inserted / total_seconds, 1),
        "reference_rate_ratio": round(inserted / total_seconds / REFERENCE_RATE, 3),
        "per_poll_acknowledgment": _percentiles(calls),
        "errors": errors,
        # Includes reaped worker processes (children_user/children_system).
        "client_cpu_seconds": round(sum(cpu_after[i] - cpu_before[i] for i in range(4)), 2),
    }
    assert not errors and inserted == DEVICES * MEASUREMENTS * SWEEPS

    # Idempotent replay of an earlier sweep (edge offline replay shape).
    seconds, outcomes = _sweep(work, tenant_id, base, 0.0)
    report["replay_duplicate_sweep"] = {
        "seconds": round(seconds, 3),
        "inserted": sum(o[1] for o in outcomes),
        "duplicates": sum(o[2] for o in outcomes),
        "errors": sum(1 for o in outcomes if o[3]),
    }
    assert report["replay_duplicate_sweep"]["inserted"] == 0

    device0 = devices[0]
    ownership = {
        "observed_tenant_id": tenant_id,
        "observed_organization_id": result["organization"],
        "observed_site_id": str(device0.site.public_id),
    }
    history_end = base - INTERVAL
    report["history_backfill"] = _backfill_history(
        [d.pk for d in devices[:HISTORY_DEVICES]], metric_ids[0], ownership, history_end
    )
    with connection.cursor() as cursor:
        cursor.execute("ANALYZE telemetry_numeric")
    report["storage_after_load"] = {
        **_relation_sizes(),
        "rows": NumericTelemetry.objects.count(),
    }

    reader = User.objects.get(email="reader@bench.test")
    client = APIClient()
    client.force_authenticate(reader)
    headers = {"HTTP_X_TENANT_ID": tenant_id, "HTTP_X_ORGANIZATION_ID": result["organization"]}
    metric0 = str(device0.device_model.model_metrics.get(pk=metric_ids[0]).public_id)
    metric1 = str(device0.device_model.model_metrics.get(pk=metric_ids[1]).public_id)
    last = base + INTERVAL * SWEEPS
    day = {"start": (history_end - timedelta(days=1)).isoformat(), "end": last.isoformat()}
    full = {
        "start": (history_end - timedelta(days=HISTORY_DAYS)).isoformat(),
        "end": last.isoformat(),
    }
    device_path = f"/api/v1/analytics/devices/{device0.public_id}"
    report["queries"] = {
        "latest_freshness": _timed_get(
            client,
            f"/api/v1/telemetry/devices/{device0.public_id}/metrics/{metric1}/freshness/",
            {"max_age_seconds": 3600},
            headers,
            REPEATS,
        ),
        "consumption_1_day": _timed_get(
            client, f"{device_path}/consumption/", {"metric": metric0, **day}, headers, REPEATS
        ),
        f"consumption_{HISTORY_DAYS}_days": _timed_get(
            client, f"{device_path}/consumption/", {"metric": metric0, **full}, headers, REPEATS
        ),
        "dashboard_widget_1_day": _timed_get(
            client,
            "/api/v1/workspace/dashboards/overview/widgets/d0_energy/",
            day,
            headers,
            REPEATS,
        ),
        "dashboard_listing": _timed_get(
            client, "/api/v1/workspace/dashboards/", {}, headers, REPEATS
        ),
    }
    report["runner_max_rss_mb"] = round(
        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1
    )
    text = json.dumps(report, indent=2, sort_keys=True)
    print(text, flush=True)
    output = Path("/qualification")
    if output.is_dir():
        (output / "benchmark.json").write_text(text)
    for name, measured in report["queries"].items():
        assert measured["statuses"] == [200], (name, measured)
