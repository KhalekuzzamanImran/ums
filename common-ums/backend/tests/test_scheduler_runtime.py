from datetime import timedelta
from unittest.mock import Mock

import pytest
from apps.configuration.models import CollectionConfigurationRevision
from apps.metrics.models import DeviceModelMetric, Metric, ModbusMetricMapping, SnmpMetricMapping
from apps.scheduler.models import CollectionSchedule, PollRun, PollRunStatus
from apps.scheduler.services.runtime import PollRunService
from apps.scheduler.tasks import dispatch_due_schedules, recover_stale_runs
from apps.telemetry.envelopes import TelemetryEnvelope
from apps.telemetry.models import IngestionBatch, LatestNumericTelemetry
from collectors.common.base import (
    CollectorResult,
    CollectorTimeoutError,
    MetricCollectionError,
    ProtocolAdapterRegistry,
)
from collectors.common.execution import CollectorExecutionService
from django.utils import timezone

from .test_worker_tenant_scope import resources as resources

pytestmark = [pytest.mark.postgres, pytest.mark.django_db]


def create_measurement(device):
    return DeviceModelMetric.objects.create(
        device_model=device.device_model,
        metric=Metric.objects.create(
            code="RUNTIME_VOLTAGE", name="Voltage", value_type="NUMERIC", semantic="GAUGE"
        ),
    )


def test_schedule_dispatch_routes_scoped_snapshots_to_the_protocol_workers(resources, monkeypatch):
    (tenant, foreign_tenant), (snmp, modbus) = resources
    modbus.protocol = "MODBUS_TCP"
    modbus.save(update_fields=["protocol"])
    now = timezone.now()
    monkeypatch.setattr("apps.scheduler.services.runtime.timezone.now", lambda: now)
    measurement = create_measurement(snmp.device)
    snmp_mapping = SnmpMetricMapping.objects.create(device_model_metric=measurement, oid="1.3.6")
    modbus_mapping = ModbusMetricMapping.objects.create(device_model_metric=measurement, address=0)
    snmp_dispatch = Mock()
    modbus_dispatch = Mock()
    monkeypatch.setattr("collectors.snmp.tasks.execute_poll_run.delay", snmp_dispatch)
    monkeypatch.setattr("collectors.modbus.tasks.execute_poll_run.delay", modbus_dispatch)

    schedules = []
    for endpoint in (snmp, modbus):
        revision = CollectionConfigurationRevision.objects.create(
            device=endpoint.device,
            revision=1,
            snapshot={"metric_ids": [measurement.pk]},
            checksum=f"runtime-{endpoint.pk}",
        )
        schedules.append(
            CollectionSchedule.objects.create(
                device=endpoint.device,
                endpoint=endpoint,
                configuration_revision=revision,
                interval_seconds=60,
                timeout_seconds=3,
                retry_count=1,
                next_run_at=now,
            )
        )
    foreign_schedule = schedules[1]
    foreign_schedule.endpoint = snmp
    foreign_schedule.save(update_fields=["endpoint"])
    assert dispatch_due_schedules() == 1
    snmp_run = PollRun.objects.get(schedule=schedules[0])
    snmp_dispatch.assert_called_once_with(poll_run_id=snmp_run.pk, tenant_id=str(tenant.public_id))
    modbus_dispatch.assert_not_called()
    assert snmp_run.metrics_expected == 1
    assert snmp_run.max_attempts == 2
    assert snmp_run.run_metrics.get().mapping_public_id == snmp_mapping.public_id
    schedules[0].refresh_from_db()
    assert schedules[0].last_run_at == now
    assert schedules[0].next_run_at == now + timedelta(minutes=1)

    foreign_schedule.endpoint = modbus
    foreign_schedule.save(update_fields=["endpoint"])
    assert dispatch_due_schedules() == 1
    modbus_run = PollRun.objects.get(schedule=foreign_schedule)
    modbus_dispatch.assert_called_once_with(
        poll_run_id=modbus_run.pk, tenant_id=str(foreign_tenant.public_id)
    )
    assert modbus_run.run_metrics.get().mapping_public_id == modbus_mapping.public_id
    assert dispatch_due_schedules() == 0
    assert PollRun.objects.count() == 2


def test_retained_collector_records_retry_partial_result_and_stale_recovery(resources, monkeypatch):
    (tenant, _), (endpoint, foreign) = resources
    now = timezone.now()
    measurement = create_measurement(endpoint.device)
    revision = CollectionConfigurationRevision.objects.create(
        device=endpoint.device, revision=1, snapshot={"timeout_seconds": 2}, checksum="runtime"
    )
    runs = PollRun.objects
    run_fields = {
        "device": endpoint.device,
        "endpoint": endpoint,
        "configuration_revision": revision,
        "scheduled_for": now,
    }
    run = runs.create(**run_fields, max_attempts=2)
    adapter = Mock()
    monkeypatch.setattr(ProtocolAdapterRegistry, "get", lambda _: adapter)
    adapter.execute.side_effect = [
        CollectorTimeoutError("synthetic timeout"),
        CollectorResult(
            envelopes=(
                TelemetryEnvelope.numeric(
                    device_id=endpoint.device_id,
                    device_model_metric_id=measurement.pk,
                    observed_at=now,
                    value=5,
                    source_protocol="SNMP",
                ),
            ),
            errors=(MetricCollectionError(measurement.pk, "BAD_SAMPLE", "synthetic error"),),
        ),
    ]
    scope = {"tenant_id": tenant.public_id, "protocol": "SNMP", "worker_id": "test-worker"}
    with pytest.raises(CollectorTimeoutError):
        CollectorExecutionService.execute(run.pk, **scope)
    run.refresh_from_db()
    assert run.status == PollRunStatus.QUEUED
    assert run.attempts.get().error_code == "TIMEOUT"

    result = CollectorExecutionService.execute(run.pk, **scope)
    assert result.status == PollRunStatus.PARTIAL
    assert (result.metrics_succeeded, result.metrics_failed, result.attempt_count) == (1, 1, 2)
    assert (
        result.attempts.order_by("-attempt_number").first().response_metadata["ingestion_batch_id"]
    )
    assert LatestNumericTelemetry.objects.get(device=endpoint.device).observed_tenant_id == (
        tenant.public_id
    )
    assert CollectorExecutionService.execute(run.pk, **scope) is None
    assert adapter.execute.call_count == 2
    assert adapter.execute.call_args.args[0].timeout_seconds == 2

    unscoped = runs.create(**run_fields)
    adapter.execute.side_effect = None
    adapter.execute.return_value = CollectorResult(
        envelopes=(
            TelemetryEnvelope.numeric(
                device_id=foreign.device_id,
                device_model_metric_id=measurement.pk,
                observed_at=now,
                value=9,
                source_protocol="SNMP",
            ),
        )
    )
    assert CollectorExecutionService.execute(unscoped.pk, **scope).status == PollRunStatus.FAILED
    assert unscoped.attempts.get().error_code == "INGESTION_SCOPE_REJECTED"
    assert not LatestNumericTelemetry.objects.filter(device=foreign.device).exists()

    stale = runs.create(**run_fields)

    def late_adapter_result(context):
        runs.filter(pk=context.poll_run.pk).update(started_at=now - timedelta(minutes=10))
        assert recover_stale_runs() == 1
        return CollectorResult(
            envelopes=(
                TelemetryEnvelope.numeric(
                    device_id=endpoint.device_id,
                    device_model_metric_id=measurement.pk,
                    observed_at=timezone.now(),
                    value=10,
                    source_protocol="SNMP",
                ),
            )
        )

    adapter.execute.side_effect = late_adapter_result
    assert CollectorExecutionService.execute(stale.pk, **scope).status == PollRunStatus.FAILED
    stale.refresh_from_db()
    assert stale.error_code == "STALE_RUN"
    expired_attempt = stale.attempts.get()
    assert expired_attempt.status == PollRunStatus.FAILED
    assert expired_attempt.error_code == "STALE_RUN"
    assert PollRunService.finish(stale, expired_attempt, succeeded=1, failed=0).status == (
        PollRunStatus.FAILED
    )
    assert not PollRunService.fail(stale, expired_attempt, "LATE_ERROR", "", retryable=True)
    assert not IngestionBatch.objects.filter(poll_run=stale).exists()
    assert LatestNumericTelemetry.objects.get(device=endpoint.device).value == 5
    assert recover_stale_runs() == 0
