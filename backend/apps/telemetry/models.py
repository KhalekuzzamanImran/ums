from apps.common.models import BaseModel
from apps.devices.models import Device
from apps.metrics.models import DeviceModelMetric
from apps.scheduler.models import PollRun
from django.db import models
from django.db.models.expressions import RawSQL


class QualityCode(models.TextChoices):
    GOOD = "GOOD", "Good"
    UNCERTAIN = "UNCERTAIN", "Uncertain"
    BAD = "BAD", "Bad"
    STALE = "STALE", "Stale"
    TIMEOUT = "TIMEOUT", "Timeout"
    COMMUNICATION_ERROR = "COMMUNICATION_ERROR", "Communication Error"
    PARSE_ERROR = "PARSE_ERROR", "Parse Error"
    OUT_OF_RANGE = "OUT_OF_RANGE", "Out of Range"
    DEVICE_ERROR = "DEVICE_ERROR", "Device Error"


class IngestionBatch(BaseModel):
    poll_run = models.ForeignKey(
        PollRun, null=True, blank=True, on_delete=models.SET_NULL, related_name="ingestion_batches"
    )
    source_protocol = models.CharField(max_length=30, db_index=True)
    received_count = models.PositiveIntegerField(default=0)
    inserted_count = models.PositiveIntegerField(default=0)
    duplicate_count = models.PositiveIntegerField(default=0)
    rejected_count = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)


class ObservationOwnership(models.Model):
    observed_tenant_id = models.UUIDField(null=True, editable=False)
    observed_organization_id = models.UUIDField(null=True, editable=False)
    observed_site_id = models.UUIDField(null=True, editable=False)
    observed_location_id = models.UUIDField(null=True, editable=False)

    class Meta:
        abstract = True


class NumericTelemetry(ObservationOwnership):
    pk = models.CompositePrimaryKey("observed_at", "id")
    id = models.BigIntegerField(
        editable=False,
        db_default=RawSQL(
            "nextval(pg_get_serial_sequence('telemetry_numeric', 'id')::regclass)", ()
        ),
    )
    observed_at = models.DateTimeField()
    device = models.ForeignKey(Device, on_delete=models.DO_NOTHING, db_constraint=False)
    device_model_metric = models.ForeignKey(
        DeviceModelMetric, on_delete=models.DO_NOTHING, db_constraint=False
    )
    value = models.FloatField()
    quality = models.CharField(max_length=30, choices=QualityCode.choices, default=QualityCode.GOOD)
    source_protocol = models.CharField(max_length=30)
    event_key = models.CharField(max_length=64)
    ingestion_batch_id = models.BigIntegerField()

    class Meta:
        db_table = "telemetry_numeric"
        constraints = [
            models.UniqueConstraint(fields=["observed_at", "event_key"], name="uq_numeric_event")
        ]
        indexes = [models.Index(fields=["device", "device_model_metric", "-observed_at"])]


class StateTelemetry(ObservationOwnership):
    pk = models.CompositePrimaryKey("observed_at", "id")
    id = models.BigIntegerField(
        editable=False,
        db_default=RawSQL("nextval(pg_get_serial_sequence('telemetry_state', 'id')::regclass)", ()),
    )
    observed_at = models.DateTimeField()
    device = models.ForeignKey(Device, on_delete=models.DO_NOTHING, db_constraint=False)
    device_model_metric = models.ForeignKey(
        DeviceModelMetric, on_delete=models.DO_NOTHING, db_constraint=False
    )
    value = models.CharField(max_length=512)
    quality = models.CharField(max_length=30, choices=QualityCode.choices, default=QualityCode.GOOD)
    source_protocol = models.CharField(max_length=30)
    event_key = models.CharField(max_length=64)
    ingestion_batch_id = models.BigIntegerField()

    class Meta:
        db_table = "telemetry_state"
        constraints = [
            models.UniqueConstraint(fields=["observed_at", "event_key"], name="uq_state_event")
        ]
        indexes = [models.Index(fields=["device", "device_model_metric", "-observed_at"])]


class LatestNumericTelemetry(ObservationOwnership):
    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="latest_numeric")
    device_model_metric = models.ForeignKey(
        DeviceModelMetric, on_delete=models.CASCADE, related_name="latest_numeric"
    )
    observed_at = models.DateTimeField()
    value = models.FloatField()
    quality = models.CharField(max_length=30, choices=QualityCode.choices)
    source_protocol = models.CharField(max_length=30)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["device", "device_model_metric"], name="uq_latest_numeric"
            )
        ]


class LatestStateTelemetry(ObservationOwnership):
    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="latest_state")
    device_model_metric = models.ForeignKey(
        DeviceModelMetric, on_delete=models.CASCADE, related_name="latest_state"
    )
    observed_at = models.DateTimeField()
    value = models.CharField(max_length=512)
    quality = models.CharField(max_length=30, choices=QualityCode.choices)
    source_protocol = models.CharField(max_length=30)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["device", "device_model_metric"], name="uq_latest_state"
            )
        ]
