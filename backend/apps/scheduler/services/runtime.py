from datetime import timedelta

from apps.metrics.models import DeviceModelMetric, ModbusMetricMapping, SnmpMetricMapping
from apps.scheduler.models import (
    CollectionSchedule,
    PollRun,
    PollRunAttempt,
    PollRunMetric,
    PollRunStatus,
)
from apps.tenancy.worker_scope import endpoint_relationships, scoped_organizations
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone


class PollRunService:
    @staticmethod
    def lock_current_attempt(run, attempt):
        if attempt.poll_run_id != run.pk:
            return False
        return (
            PollRun.objects.select_for_update()
            .filter(pk=run.pk, status=PollRunStatus.RUNNING, attempt_count=attempt.attempt_number)
            .exists()
        )

    @staticmethod
    @transaction.atomic
    def claim(run_id, *, tenant_id, protocol, worker_id=""):
        run = (
            PollRun.objects.select_for_update(of=("self",))
            .filter(
                scoped_organizations("device__organization"),
                endpoint_relationships("endpoint"),
                Q(schedule__isnull=True)
                | Q(schedule__device_id=F("device_id"), schedule__endpoint_id=F("endpoint_id")),
                id=run_id,
                device__organization__tenant__public_id=tenant_id,
                endpoint__protocol=protocol,
                endpoint__device_id=F("device_id"),
                configuration_revision__device_id=F("device_id"),
                status=PollRunStatus.QUEUED,
            )
            .first()
        )
        if run is None or run.status != PollRunStatus.QUEUED:
            return None
        run.status = PollRunStatus.RUNNING
        run.started_at = timezone.now()
        run.worker_id = worker_id
        run.attempt_count += 1
        run.save(update_fields=["status", "started_at", "worker_id", "attempt_count", "updated_at"])
        attempt = PollRunAttempt.objects.create(
            poll_run=run,
            attempt_number=run.attempt_count,
            started_at=run.started_at,
            status=PollRunStatus.RUNNING,
            worker_id=worker_id,
        )
        return run, attempt

    @staticmethod
    @transaction.atomic
    def finish(run, attempt, *, succeeded, failed, metadata=None):
        if not PollRunService.lock_current_attempt(run, attempt):
            run.refresh_from_db()
            return run
        now = timezone.now()
        status = (
            PollRunStatus.SUCCEEDED
            if failed == 0
            else PollRunStatus.PARTIAL
            if succeeded
            else PollRunStatus.FAILED
        )
        run.status = status
        run.finished_at = now
        run.metrics_succeeded = succeeded
        run.metrics_failed = failed
        run.save(
            update_fields=[
                "status",
                "finished_at",
                "metrics_succeeded",
                "metrics_failed",
                "updated_at",
            ]
        )
        attempt.status = status
        attempt.finished_at = now
        attempt.response_metadata = metadata or {}
        attempt.save(update_fields=["status", "finished_at", "response_metadata", "updated_at"])
        return run

    @staticmethod
    @transaction.atomic
    def fail(run, attempt, code, message, retryable=False):
        if not PollRunService.lock_current_attempt(run, attempt):
            run.refresh_from_db()
            return False
        now = timezone.now()
        can_retry = retryable and run.attempt_count < run.max_attempts
        run.status = PollRunStatus.QUEUED if can_retry else PollRunStatus.FAILED
        run.error_code = code
        run.error_message = message[:4000]
        run.finished_at = None if can_retry else now
        run.save(
            update_fields=["status", "error_code", "error_message", "finished_at", "updated_at"]
        )
        attempt.status = PollRunStatus.FAILED
        attempt.error_code = code
        attempt.error_message = message[:4000]
        attempt.finished_at = now
        attempt.save(
            update_fields=["status", "error_code", "error_message", "finished_at", "updated_at"]
        )
        return can_retry


class SchedulerService:
    @classmethod
    def dispatch_due(cls, batch_size=100):
        now = timezone.now()
        created = []
        with transaction.atomic():
            schedules = list(
                CollectionSchedule.objects.select_for_update(skip_locked=True, of=("self",))
                .filter(
                    scoped_organizations("device__organization"),
                    endpoint_relationships("endpoint"),
                    endpoint__device_id=F("device_id"),
                    configuration_revision__device_id=F("device_id"),
                    endpoint__protocol__in=["SNMP", "MODBUS_TCP"],
                    is_active=True,
                    next_run_at__lte=now,
                )
                .select_related("device", "endpoint", "configuration_revision")
                .order_by("next_run_at")[:batch_size]
            )
            for schedule in schedules:
                snapshot = schedule.configuration_revision.snapshot
                run = PollRun.objects.create(
                    schedule=schedule,
                    device=schedule.device,
                    endpoint=schedule.endpoint,
                    configuration_revision=schedule.configuration_revision,
                    scheduled_for=schedule.next_run_at,
                    queued_at=now,
                    max_attempts=schedule.retry_count + 1,
                    metrics_expected=len(snapshot.get("metric_ids", [])),
                )
                metric_ids = snapshot.get("metric_ids", [])
                model_metrics = DeviceModelMetric.objects.filter(
                    id__in=metric_ids, device_model=schedule.device.device_model, is_active=True
                )
                run_metric_rows = []
                for index, model_metric in enumerate(model_metrics.order_by("sort_order", "id")):
                    if schedule.endpoint.protocol == "SNMP":
                        mapping = (
                            SnmpMetricMapping.objects.filter(
                                device_model_metric=model_metric, is_active=True
                            )
                            .order_by("priority", "id")
                            .first()
                        )
                        mapping_type = "SNMP"
                    elif schedule.endpoint.protocol == "MODBUS_TCP":
                        mapping = (
                            ModbusMetricMapping.objects.filter(
                                device_model_metric=model_metric, is_active=True
                            )
                            .order_by("priority", "id")
                            .first()
                        )
                        mapping_type = "MODBUS_TCP"
                    else:
                        mapping = None
                        mapping_type = schedule.endpoint.protocol
                    if mapping is not None:
                        run_metric_rows.append(
                            PollRunMetric(
                                poll_run=run,
                                device_model_metric=model_metric,
                                mapping_type=mapping_type,
                                mapping_public_id=mapping.public_id,
                                sort_order=index,
                            )
                        )
                PollRunMetric.objects.bulk_create(run_metric_rows)
                run.metrics_expected = len(run_metric_rows)
                run.save(update_fields=["metrics_expected", "updated_at"])
                created.append(run.id)
                schedule.last_run_at = schedule.next_run_at
                schedule.next_run_at = schedule.next_run_at + timedelta(
                    seconds=schedule.interval_seconds
                )
                schedule.save(update_fields=["last_run_at", "next_run_at", "updated_at"])
        return created

    @staticmethod
    @transaction.atomic
    def recover_stale(max_age_seconds=300, batch_size=100):
        now = timezone.now()
        cutoff = now - timedelta(seconds=max_age_seconds)
        stale_ids = list(
            PollRun.objects.select_for_update(skip_locked=True)
            .filter(status=PollRunStatus.RUNNING, started_at__lt=cutoff)
            .order_by("started_at", "pk")
            .values_list("pk", flat=True)[:batch_size]
        )
        outcome = {
            "status": PollRunStatus.FAILED,
            "error_code": "STALE_RUN",
            "error_message": "Worker did not finish within watchdog window",
            "finished_at": now,
            "updated_at": now,
        }
        PollRunAttempt.objects.filter(
            poll_run_id__in=stale_ids,
            attempt_number=F("poll_run__attempt_count"),
            status=PollRunStatus.RUNNING,
        ).update(**outcome)
        return PollRun.objects.filter(pk__in=stale_ids).update(**outcome)
