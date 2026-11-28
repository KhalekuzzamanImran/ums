from apps.common.models import ActiveModel, BaseModel
from apps.configuration.models import CollectionConfigurationRevision
from apps.devices.models import Device, DeviceEndpoint
from apps.metrics.models import DeviceModelMetric
from django.db import models


class PollRunStatus(models.TextChoices):
    QUEUED = "QUEUED", "Queued"
    RUNNING = "RUNNING", "Running"
    SUCCEEDED = "SUCCEEDED", "Succeeded"
    PARTIAL = "PARTIAL", "Partial"
    FAILED = "FAILED", "Failed"
    CANCELLED = "CANCELLED", "Cancelled"


class CollectionSchedule(ActiveModel):
    device = models.OneToOneField(
        Device, on_delete=models.CASCADE, related_name="collection_schedule"
    )
    endpoint = models.ForeignKey(DeviceEndpoint, on_delete=models.PROTECT, related_name="schedules")
    configuration_revision = models.ForeignKey(
        CollectionConfigurationRevision, on_delete=models.PROTECT, related_name="schedules"
    )
    interval_seconds = models.PositiveIntegerField()
    timeout_seconds = models.PositiveIntegerField()
    retry_count = models.PositiveSmallIntegerField()
    next_run_at = models.DateTimeField(db_index=True)
    last_run_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["is_active", "next_run_at"])]


class PollRun(BaseModel):
    schedule = models.ForeignKey(
        CollectionSchedule,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="poll_runs",
    )
    device = models.ForeignKey(Device, on_delete=models.PROTECT, related_name="poll_runs")
    endpoint = models.ForeignKey(DeviceEndpoint, on_delete=models.PROTECT, related_name="poll_runs")
    configuration_revision = models.ForeignKey(
        CollectionConfigurationRevision, on_delete=models.PROTECT, related_name="poll_runs"
    )
    scheduled_for = models.DateTimeField(db_index=True)
    queued_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=20, choices=PollRunStatus.choices, default=PollRunStatus.QUEUED, db_index=True
    )
    max_attempts = models.PositiveSmallIntegerField(default=1)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    metrics_expected = models.PositiveIntegerField(default=0)
    metrics_succeeded = models.PositiveIntegerField(default=0)
    metrics_failed = models.PositiveIntegerField(default=0)
    worker_id = models.CharField(max_length=255, blank=True)
    error_code = models.CharField(max_length=100, blank=True)
    error_message = models.TextField(blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["status", "scheduled_for"]),
            models.Index(fields=["device", "scheduled_for"]),
        ]


class PollRunMetric(BaseModel):
    poll_run = models.ForeignKey(PollRun, on_delete=models.CASCADE, related_name="run_metrics")
    device_model_metric = models.ForeignKey(
        DeviceModelMetric, on_delete=models.PROTECT, related_name="poll_run_metrics"
    )
    mapping_type = models.CharField(max_length=30)
    mapping_public_id = models.UUIDField()
    sort_order = models.PositiveIntegerField(default=100)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["poll_run", "device_model_metric"], name="uq_poll_run_metric"
            )
        ]


class PollRunAttempt(BaseModel):
    poll_run = models.ForeignKey(PollRun, on_delete=models.CASCADE, related_name="attempts")
    attempt_number = models.PositiveSmallIntegerField()
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=20, choices=PollRunStatus.choices, default=PollRunStatus.RUNNING
    )
    worker_id = models.CharField(max_length=255, blank=True)
    error_code = models.CharField(max_length=100, blank=True)
    error_message = models.TextField(blank=True)
    response_metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["poll_run", "attempt_number"], name="uq_poll_attempt_number"
            )
        ]
