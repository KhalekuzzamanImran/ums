from dataclasses import dataclass

from apps.devices.models import Device
from apps.telemetry.models import (
    IngestionBatch,
    LatestNumericTelemetry,
    LatestStateTelemetry,
    NumericTelemetry,
    StateTelemetry,
)
from django.db import transaction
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
    def ingest(cls, envelopes, source_protocol, poll_run=None):
        envelopes = list(envelopes)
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
            )
            if item.value_type == "NUMERIC":
                numeric.append(NumericTelemetry(value=float(item.value), **common))
            else:
                state.append(StateTelemetry(value=str(item.value), **common))
        NumericTelemetry.objects.bulk_create(numeric, ignore_conflicts=True, batch_size=2000)
        StateTelemetry.objects.bulk_create(state, ignore_conflicts=True, batch_size=2000)
        for item in envelopes:
            cls._update_latest(item)
        inserted = len(numeric) + len(state)
        batch.inserted_count = inserted
        batch.completed_at = timezone.now()
        batch.save(update_fields=["inserted_count", "completed_at", "updated_at"])
        if poll_run and inserted:
            Device.objects.filter(id=poll_run.device_id).update(
                last_seen_at=max(x.observed_at for x in envelopes)
            )
        return IngestionResult(batch.id, inserted, 0, 0)

    @staticmethod
    def _update_latest(item):
        model = LatestNumericTelemetry if item.value_type == "NUMERIC" else LatestStateTelemetry
        existing = model.objects.filter(
            device_id=item.device_id, device_model_metric_id=item.device_model_metric_id
        ).first()
        if existing and existing.observed_at > item.observed_at:
            return
        defaults = {
            "observed_at": item.observed_at,
            "value": float(item.value) if item.value_type == "NUMERIC" else str(item.value),
            "quality": item.quality,
            "source_protocol": item.source_protocol,
        }
        model.objects.update_or_create(
            device_id=item.device_id,
            device_model_metric_id=item.device_model_metric_id,
            defaults=defaults,
        )
