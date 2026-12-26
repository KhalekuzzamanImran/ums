from apps.common.models import ActiveModel, BaseModel
from apps.organizations.models import Organization
from django.conf import settings
from django.db import models


class ReportFormat(models.TextChoices):
    CSV = "CSV", "CSV"
    XLSX = "XLSX", "Excel"
    PDF = "PDF", "PDF"


class ReportRunStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    QUEUED = "QUEUED", "Queued"
    RUNNING = "RUNNING", "Running"
    SUCCEEDED = "SUCCEEDED", "Succeeded"
    FAILED = "FAILED", "Failed"
    CANCELLED = "CANCELLED", "Cancelled"


class ReportDefinition(ActiveModel):
    organization = models.ForeignKey(
        Organization,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="report_definitions",
    )
    code = models.CharField(max_length=100)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    data_source = models.CharField(max_length=30)
    handler_key = models.CharField(max_length=100)
    default_format = models.CharField(
        max_length=10, choices=ReportFormat.choices, default=ReportFormat.XLSX
    )
    allowed_formats = models.JSONField(default=list, blank=True)
    default_parameters = models.JSONField(default=dict, blank=True)
    retention_days = models.PositiveIntegerField(default=90)


class ReportParameter(BaseModel):
    definition = models.ForeignKey(
        ReportDefinition, on_delete=models.CASCADE, related_name="parameters"
    )
    key = models.CharField(max_length=100)
    label = models.CharField(max_length=150)
    data_type = models.CharField(max_length=30)
    is_required = models.BooleanField(default=False)
    default_value = models.JSONField(null=True, blank=True)
    validation = models.JSONField(default=dict, blank=True)
    display_order = models.PositiveIntegerField(default=100)


class ReportSchedule(ActiveModel):
    execution_actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT
    )
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="report_schedules"
    )
    definition = models.ForeignKey(
        ReportDefinition, on_delete=models.PROTECT, related_name="schedules"
    )
    name = models.CharField(max_length=200)
    cron_expression = models.CharField(max_length=100)
    timezone = models.CharField(max_length=64, default="UTC")
    parameters = models.JSONField(default=dict, blank=True)
    output_format = models.CharField(max_length=10, choices=ReportFormat.choices)
    next_run_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_run_at = models.DateTimeField(null=True, blank=True)
    lookback_hours = models.PositiveSmallIntegerField(null=True, blank=True)


class ReportRun(BaseModel):
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="report_runs"
    )
    definition = models.ForeignKey(ReportDefinition, on_delete=models.PROTECT, related_name="runs")
    schedule = models.ForeignKey(
        ReportSchedule, null=True, blank=True, on_delete=models.SET_NULL, related_name="runs"
    )
    trigger_type = models.CharField(max_length=20, default="MANUAL")
    status = models.CharField(
        max_length=20,
        choices=ReportRunStatus.choices,
        default=ReportRunStatus.PENDING,
        db_index=True,
    )
    output_format = models.CharField(max_length=10, choices=ReportFormat.choices)
    parameters = models.JSONField(default=dict)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="requested_reports",
    )
    requested_at = models.DateTimeField()
    scheduled_for = models.DateTimeField(null=True, blank=True)
    scheduled_handler_key = models.CharField(max_length=100, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    row_count = models.PositiveBigIntegerField(null=True, blank=True)
    error_code = models.CharField(max_length=100, blank=True)
    error_message = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("schedule", "scheduled_for"), name="uq_report_schedule_slot"
            )
        ]


class ReportArtifact(BaseModel):
    report_run = models.ForeignKey(ReportRun, on_delete=models.CASCADE, related_name="artifacts")
    file_name = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100)
    file_size = models.PositiveBigIntegerField()
    checksum_sha256 = models.CharField(max_length=64)
    storage_backend = models.CharField(max_length=20)
    storage_bucket = models.CharField(max_length=255, blank=True)
    storage_key = models.CharField(max_length=1024)
    status = models.CharField(max_length=20, default="AVAILABLE")
    expires_at = models.DateTimeField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
