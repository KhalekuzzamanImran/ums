from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from threading import Barrier

import pytest
from apps.metrics.models import DeviceModelMetric, Metric
from apps.organizations.models import Location
from apps.telemetry.envelopes import TelemetryEnvelope
from apps.telemetry.models import (
    LatestNumericTelemetry,
    LatestStateTelemetry,
    NumericTelemetry,
    StateTelemetry,
)
from apps.telemetry.services.ingestion import TelemetryIngestionService
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, connections
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from .test_worker_tenant_scope import resources as resources

pytestmark = [pytest.mark.postgres, pytest.mark.timescale, pytest.mark.django_db(transaction=True)]

OLD = [("telemetry", "0003_latestnumerictelemetry_observed_tenant_id_and_more")]
NEW = [("telemetry", "0004_historical_composite_keys")]


def test_upgrade_and_ingest_on_real_hypertables(resources):
    (tenant, _), (endpoint, _) = resources
    device = endpoint.device
    device.location = Location.objects.create(site=device.site, code="L1", name="Test floor")
    device.save(update_fields=["location"])
    metric = DeviceModelMetric.objects.create(
        device_model=device.device_model,
        metric=Metric.objects.create(
            code="tem", name="Temperature", semantic="GAUGE", value_type="NUMERIC"
        ),
    )
    state_metric = DeviceModelMetric.objects.create(
        device_model=device.device_model,
        metric=Metric.objects.create(code="fan", name="Fan", semantic="STATE", value_type="STATE"),
    )
    now = timezone.now()
    old_time = now - timedelta(hours=1)
    assert connection.settings_dict["NAME"] == "test_common_ums_qualification"
    assert connection.settings_dict["HOST"] == "127.0.0.1"
    assert str(connection.settings_dict["PORT"]) == "55432"

    legacy_ids = {}
    executor = MigrationExecutor(connection)
    executor.migrate(OLD)
    try:
        old_apps = MigrationExecutor(connection).loader.project_state(OLD).apps
        for name, binding, value in (
            ("NumericTelemetry", metric, 17),
            ("StateTelemetry", state_metric, "OFF"),
        ):
            legacy = old_apps.get_model("telemetry", name).objects.create(
                device_id=device.id,
                device_model_metric_id=binding.id,
                observed_at=old_time,
                source_protocol="SNMP",
                observed_tenant_id=tenant.public_id,
                observed_organization_id=device.organization.public_id,
                observed_site_id=device.site.public_id,
                observed_location_id=device.location.public_id,
                event_key=f"historical-{name}",
                value=value,
                ingestion_batch_id=1,
            )
            legacy_ids[name] = legacy.id
        with pytest.raises(CommandError, match="omit observed_at"):
            call_command("configure_timescale", "--check")
    finally:
        MigrationExecutor(connection).migrate(NEW)

    with connection.cursor() as cursor:
        cursor.execute(
            "CREATE UNIQUE INDEX qualification_extra_unique ON telemetry_numeric (id) "
            "INCLUDE (observed_at)"
        )
        try:
            with pytest.raises(CommandError, match="qualification_extra_unique"):
                call_command("configure_timescale", "--check")
        finally:
            cursor.execute("DROP INDEX qualification_extra_unique")

    call_command("configure_timescale")
    call_command("configure_timescale")
    call_command("verify_timescale_policies")
    with connection.cursor() as cursor:
        cursor.execute("SELECT extversion FROM pg_extension WHERE extname = 'timescaledb'")
        assert cursor.fetchone() == ("2.32.1",)
        cursor.execute(
            """
            SELECT hypertable_name FROM timescaledb_information.hypertables
            WHERE hypertable_schema = current_schema()
            """
        )
        assert {name for (name,) in cursor} == {"telemetry_numeric", "telemetry_state"}
        cursor.execute(
            "SELECT time_bucket(INTERVAL '1 day', observed_at), count(*) "
            "FROM telemetry_numeric GROUP BY 1"
        )
        assert cursor.fetchone()[1] == 1

    fields = (
        "id",
        "observed_at",
        "device_id",
        "device_model_metric_id",
        "value",
        "quality",
        "source_protocol",
        "event_key",
        "ingestion_batch_id",
        "observed_tenant_id",
        "observed_organization_id",
        "observed_site_id",
        "observed_location_id",
    )
    for model, binding, value in (
        (NumericTelemetry, metric, 17),
        (StateTelemetry, state_metric, "OFF"),
    ):
        legacy_id = legacy_ids[model.__name__]
        expected = (
            legacy_id,
            old_time,
            device.id,
            binding.id,
            value,
            "GOOD",
            "SNMP",
            f"historical-{model.__name__}",
            1,
            tenant.public_id,
            device.organization.public_id,
            device.site.public_id,
            device.location.public_id,
        )
        assert list(model.objects.values_list(*fields)) == [expected]
        assert model.objects.get(pk=(old_time, legacy_id)).id == legacy_id
        with connection.cursor() as cursor:
            constraints = connection.introspection.get_constraints(cursor, model._meta.db_table)
            assert [item["columns"] for item in constraints.values() if item["primary_key"]] == [
                ["observed_at", "id"]
            ]
            assert any(
                item["unique"] and item["columns"] == ["observed_at", "event_key"]
                for item in constraints.values()
            )
    with pytest.raises(RuntimeError, match="requires a restore"):
        MigrationExecutor(connection).migrate(OLD)
    assert NEW[0] in MigrationExecutor(connection).loader.applied_migrations

    reading = TelemetryEnvelope.numeric(
        device_id=device.id,
        device_model_metric_id=metric.id,
        observed_at=now,
        source_protocol="SNMP",
        value=25,
    )
    state = TelemetryEnvelope.state(
        device_id=device.id,
        device_model_metric_id=state_metric.id,
        observed_at=now,
        source_protocol="SNMP",
        value="ON",
    )
    gate = Barrier(2)

    def submit():
        try:
            gate.wait(timeout=10)
            return TelemetryIngestionService.ingest(
                [reading, state], "SNMP", tenant_id=tenant.public_id, endpoint_id=endpoint.id
            )
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as executor:
        jobs = [executor.submit(submit) for _ in range(2)]
        results = [future.result(timeout=20) for future in jobs]
    assert sorted((result.inserted, result.duplicates) for result in results) == [(0, 2), (2, 0)]
    delayed = replace(reading, value=19, observed_at=now - timedelta(minutes=5))
    assert (
        TelemetryIngestionService.ingest(
            [delayed], "SNMP", tenant_id=tenant.public_id, endpoint_id=endpoint.id
        ).inserted
        == 1
    )
    assert LatestNumericTelemetry.objects.get().value == 25
    assert LatestStateTelemetry.objects.get().value == "ON"
    window = NumericTelemetry.objects.filter(
        device=device,
        device_model_metric=metric,
        observed_at__gt=old_time,
        observed_at__lte=now,
    ).order_by("observed_at", "id")
    assert list(window.values_list("value", flat=True)) == [19, 25]
    assert all(pk[1] > legacy_ids["NumericTelemetry"] for pk in window.values_list("pk", flat=True))
    assert StateTelemetry.objects.get(observed_at=now).id > legacy_ids["StateTelemetry"]
    with connection.cursor() as cursor:
        cursor.execute("SET enable_seqscan = off")
        try:
            assert "Index Cond" in window.explain()
        finally:
            cursor.execute("RESET enable_seqscan")
