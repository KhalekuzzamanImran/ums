from dataclasses import dataclass

from apps.devices.models import Device, DeviceEndpoint
from apps.metrics.models import DeviceModelMetric
from apps.telemetry.models import (
    IngestionBatch,
    LatestNumericTelemetry,
    LatestStateTelemetry,
    NumericTelemetry,
    StateTelemetry,
)
from apps.tenancy.worker_scope import WorkerScopeError, device_relationships, scoped_organizations
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone


@dataclass(frozen=True)
class IngestionResult:
    batch_id: int
    inserted: int
    duplicates: int
    rejected: int


class TelemetryIngestionService:
    @classmethod
    @transaction.atomic
    def ingest(
        cls,
        envelopes,
        source_protocol,
        *,
        tenant_id,
        endpoint_id,
        poll_run=None,
        expected_scope=None,
    ):
        envelopes = list(envelopes)
        endpoints = DeviceEndpoint.objects
        if source_protocol == "BACNET_IP":
            endpoints = endpoints.select_for_update(of=("self",))
        endpoint = (
            endpoints.filter(
                scoped_organizations("device__organization"),
                device_relationships("device"),
                device__organization__tenant__public_id=tenant_id,
                protocol=source_protocol,
                pk=endpoint_id,
                is_active=True,
            )
            .select_related("device")
            .first()
        )
        if endpoint is None or (
            poll_run is not None
            and (poll_run.endpoint_id != endpoint_id or poll_run.device_id != endpoint.device_id)
        ):
            raise WorkerScopeError("Endpoint or poll run is outside the ingestion scope.")
        device = (
            Device.objects.select_for_update(of=("self",))
            .select_related("organization", "site", "location")
            .get(pk=endpoint.device_id)
        )
        if (
            not device.organization.tenant_id
            or str(device.organization.tenant.public_id) != str(tenant_id)
            or not (device.is_active and device.site.is_active and device.organization.is_active)
            or device.site.organization_id != device.organization_id
            or (device.location_id and device.location.site_id != device.site_id)
        ):
            raise WorkerScopeError("Device ownership changed before ingestion.")
        ownership = dict(
            observed_tenant_id=device.organization.tenant.public_id,
            observed_organization_id=device.organization.public_id,
            observed_site_id=device.site.public_id,
            observed_location_id=device.location.public_id if device.location_id else None,
        )
        if source_protocol == "BACNET_IP" and expected_scope != {
            "tenant": str(ownership["observed_tenant_id"]),
            "organization": str(ownership["observed_organization_id"]),
            "site": str(ownership["observed_site_id"]),
            "device": str(device.public_id),
            "location": str(ownership["observed_location_id"]) if device.location_id else None,
        }:
            raise WorkerScopeError("Device ownership changed before ingestion.")
        metric_ids = {item.device_model_metric_id for item in envelopes}
        allowed_metrics = set(
            DeviceModelMetric.objects.filter(
                pk__in=metric_ids, device_model_id=device.device_model_id, is_active=True
            ).values_list("pk", flat=True)
        )
        if allowed_metrics != metric_ids or any(
            item.device_id != endpoint.device_id or item.source_protocol != source_protocol
            for item in envelopes
        ):
            raise WorkerScopeError("Measurements are outside the ingestion scope.")
        batch = IngestionBatch.objects.create(
            poll_run=poll_run, source_protocol=source_protocol, received_count=len(envelopes)
        )
        numeric = []
        state = []
        for item in envelopes:
            common = dict(
                observed_at=item.observed_at,
                device_id=item.device_id,
                device_model_metric_id=item.device_model_metric_id,
                quality=item.quality,
                source_protocol=item.source_protocol,
                event_key=item.event_key,
                ingestion_batch_id=batch.id,
                **ownership,
            )
            if item.value_type == "NUMERIC":
                numeric.append(NumericTelemetry(value=float(item.value), **common))
            else:
                state.append(StateTelemetry(value=str(item.value), **common))
        NumericTelemetry.objects.bulk_create(numeric, ignore_conflicts=True, batch_size=2000)
        StateTelemetry.objects.bulk_create(state, ignore_conflicts=True, batch_size=2000)
        inserted = sum(
            cls._apply_inserted_rows(model, latest, batch.pk, readings)
            for model, latest, readings in (
                (NumericTelemetry, LatestNumericTelemetry, numeric),
                (StateTelemetry, LatestStateTelemetry, state),
            )
        )
        duplicates = len(envelopes) - inserted
        batch.inserted_count = inserted
        batch.duplicate_count = duplicates
        batch.completed_at = timezone.now()
        batch.save(
            update_fields=["inserted_count", "duplicate_count", "completed_at", "updated_at"]
        )
        if poll_run and inserted:
            last_observed = max(item.observed_at for item in envelopes)
            Device.objects.filter(pk=poll_run.device_id).filter(
                Q(last_seen_at__isnull=True) | Q(last_seen_at__lt=last_observed)
            ).update(last_seen_at=last_observed)
        return IngestionResult(batch.pk, inserted, duplicates, 0)

    @staticmethod
    def _apply_inserted_rows(model, latest, batch_id, attempted):
        """Count this batch's inserted rows and advance latest values, never backwards."""
        if not attempted:
            return 0
        bounds = (
            batch_id,
            attempted[0].device_id,
            min(item.observed_at for item in attempted),
            max(item.observed_at for item in attempted),
        )
        if connection.vendor == "postgresql":
            return TelemetryIngestionService._apply_inserted_rows_set(model, latest, bounds)
        rows = model.objects.filter(
            ingestion_batch_id=batch_id,
            device_id=attempted[0].device_id,
            observed_at__gte=min(item.observed_at for item in attempted),
            observed_at__lte=max(item.observed_at for item in attempted),
        ).order_by("observed_at", "id")
        count = 0
        for row in rows:
            count += 1
            current, created = latest.objects.get_or_create(
                device_id=row.device_id,
                device_model_metric_id=row.device_model_metric_id,
                defaults={
                    "observed_at": row.observed_at,
                    "value": row.value,
                    "quality": row.quality,
                    "source_protocol": row.source_protocol,
                    "observed_tenant_id": row.observed_tenant_id,
                    "observed_organization_id": row.observed_organization_id,
                    "observed_site_id": row.observed_site_id,
                    "observed_location_id": row.observed_location_id,
                },
            )
            if not created and current.observed_at < row.observed_at:
                latest.objects.filter(pk=current.pk, observed_at__lt=row.observed_at).update(
                    observed_at=row.observed_at,
                    value=row.value,
                    quality=row.quality,
                    source_protocol=row.source_protocol,
                    observed_tenant_id=row.observed_tenant_id,
                    observed_organization_id=row.observed_organization_id,
                    observed_site_id=row.observed_site_id,
                    observed_location_id=row.observed_location_id,
                )
        return count

    @staticmethod
    def _apply_inserted_rows_set(model, latest, bounds):
        """One statement per batch: the newest inserted row per measurement updates the
        latest value only when it is strictly newer, matching the row-by-row semantics."""
        columns = (
            "device_id, device_model_metric_id, observed_at, value, quality, source_protocol, "
            "observed_tenant_id, observed_organization_id, observed_site_id, observed_location_id"
        )
        updates = ", ".join(
            f"{column} = EXCLUDED.{column}"
            for column in (
                "observed_at",
                "value",
                "quality",
                "source_protocol",
                "observed_tenant_id",
                "observed_organization_id",
                "observed_site_id",
                "observed_location_id",
            )
        )
        history, target = model._meta.db_table, latest._meta.db_table
        sql = f"""
            WITH inserted AS (
                SELECT id, {columns} FROM {history}
                WHERE ingestion_batch_id = %s AND device_id = %s
                  AND observed_at >= %s AND observed_at <= %s
            ), newest AS (
                INSERT INTO {target} ({columns})
                SELECT DISTINCT ON (device_id, device_model_metric_id) {columns}
                FROM inserted
                ORDER BY device_id, device_model_metric_id, observed_at DESC, id
                ON CONFLICT (device_id, device_model_metric_id) DO UPDATE SET {updates}
                WHERE {target}.observed_at < EXCLUDED.observed_at
                RETURNING 1
            )
            SELECT count(*) FROM inserted
        """  # noqa: S608 - table names come from model metadata, values are bound
        with connection.cursor() as cursor:
            cursor.execute(sql, bounds)
            return cursor.fetchone()[0]
