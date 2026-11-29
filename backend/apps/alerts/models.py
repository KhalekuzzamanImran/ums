from apps.business.models import DerivedMetric
from apps.common.models import ActiveModel, BaseModel
from apps.devices.models import Device
from apps.metrics.models import DeviceModelMetric
from apps.organizations.models import Organization, Site
from django.conf import settings
from django.db import models
from django.db.models import F, Q


class AlertSourceType(models.TextChoices):
    TELEMETRY = "TELEMETRY", "Telemetry"
    DERIVED_METRIC = "DERIVED_METRIC", "Derived Metric"
    DEVICE_HEALTH = "DEVICE_HEALTH", "Device Health"
    POLL_FAILURE = "POLL_FAILURE", "Poll Failure"
    SNMP_TRAP = "SNMP_TRAP", "SNMP Trap"
    TARGET = "TARGET", "Target"


class AlertSeverity(models.TextChoices):
    INFO = "INFO", "Info"
    WARNING = "WARNING", "Warning"
    MINOR = "MINOR", "Minor"
    MAJOR = "MAJOR", "Major"
    CRITICAL = "CRITICAL", "Critical"


class AlertOperator(models.TextChoices):
    GT = "GT", ">"
    GTE = "GTE", ">="
    LT = "LT", "<"
    LTE = "LTE", "<="
    EQ = "EQ", "="
    NE = "NE", "!="


class AlertStatus(models.TextChoices):
    OPEN = "OPEN", "Open"
    ACKNOWLEDGED = "ACKNOWLEDGED", "Acknowledged"
    RESOLVED = "RESOLVED", "Resolved"
    CLOSED = "CLOSED", "Closed"


class AlertRule(ActiveModel):
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="alert_rules"
    )
    site = models.ForeignKey(
        Site, null=True, blank=True, on_delete=models.CASCADE, related_name="alert_rules"
    )
    device = models.ForeignKey(
        Device, null=True, blank=True, on_delete=models.CASCADE, related_name="alert_rules"
    )
    code = models.CharField(max_length=100)
    name = models.CharField(max_length=200)
    source_type = models.CharField(max_length=30, choices=AlertSourceType.choices, db_index=True)
    severity = models.CharField(
        max_length=20, choices=AlertSeverity.choices, default=AlertSeverity.WARNING
    )
    device_model_metric = models.ForeignKey(
        DeviceModelMetric,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="alert_rules",
    )
    derived_metric = models.ForeignKey(
        DerivedMetric, null=True, blank=True, on_delete=models.PROTECT, related_name="alert_rules"
    )
    operator = models.CharField(max_length=10, choices=AlertOperator.choices, blank=True)
    threshold_value = models.DecimalField(max_digits=30, decimal_places=12, null=True, blank=True)
    clear_operator = models.CharField(max_length=10, choices=AlertOperator.choices, blank=True)
    clear_threshold_value = models.DecimalField(
        max_digits=30, decimal_places=12, null=True, blank=True
    )
    duration_seconds = models.PositiveIntegerField(default=0)
    clear_duration_seconds = models.PositiveIntegerField(default=0)
    max_age_seconds = models.PositiveIntegerField(null=True, blank=True)
    evaluation_actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="derived_alert_rules",
    )
    evaluation_interval_seconds = models.PositiveSmallIntegerField(default=30)
    next_evaluation_at = models.DateTimeField(null=True, blank=True, db_index=True)
    repeat_notification_seconds = models.PositiveIntegerField(null=True, blank=True)
    trap_oid = models.CharField(max_length=255, blank=True)
    trap_clear_oid = models.CharField(max_length=255, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "code"], name="uq_alert_rule_code"),
            models.CheckConstraint(
                condition=Q(trap_clear_oid="")
                | (
                    Q(source_type=AlertSourceType.SNMP_TRAP)
                    & ~Q(trap_oid="")
                    & ~Q(trap_clear_oid=F("trap_oid"))
                ),
                name="ck_alert_rule_distinct_trap_oids",
            ),
        ]


class AlertInstance(BaseModel):
    rule = models.ForeignKey(AlertRule, on_delete=models.PROTECT, related_name="instances")
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="alert_instances"
    )
    site = models.ForeignKey(
        Site, null=True, blank=True, on_delete=models.PROTECT, related_name="alert_instances"
    )
    device = models.ForeignKey(
        Device, null=True, blank=True, on_delete=models.PROTECT, related_name="alert_instances"
    )
    dedup_key = models.CharField(max_length=64, db_index=True)
    severity = models.CharField(max_length=20, choices=AlertSeverity.choices)
    status = models.CharField(
        max_length=20, choices=AlertStatus.choices, default=AlertStatus.OPEN, db_index=True
    )
    title = models.CharField(max_length=255)
    message = models.TextField(blank=True)
    first_triggered_at = models.DateTimeField()
    last_triggered_at = models.DateTimeField()
    occurrence_count = models.PositiveIntegerField(default=1)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="acknowledged_alerts",
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    context = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["dedup_key"],
                condition=Q(status__in=[AlertStatus.OPEN, AlertStatus.ACKNOWLEDGED]),
                name="uq_active_alert_dedup",
            )
        ]
        indexes = [models.Index(fields=["organization", "status", "severity", "last_triggered_at"])]


class AlertOccurrence(BaseModel):
    alert = models.ForeignKey(AlertInstance, on_delete=models.CASCADE, related_name="occurrences")
    occurrence_type = models.CharField(max_length=30)
    occurred_at = models.DateTimeField()
    numeric_value = models.DecimalField(max_digits=30, decimal_places=12, null=True, blank=True)
    state_value = models.CharField(max_length=512, blank=True)
    details = models.JSONField(default=dict, blank=True)


class MaintenanceWindow(ActiveModel):
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="maintenance_windows"
    )
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    starts_at = models.DateTimeField(db_index=True)
    ends_at = models.DateTimeField(db_index=True)
    suppress_alerts = models.BooleanField(default=True)
    suppress_notifications = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="maintenance_windows",
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(ends_at__gt=F("starts_at")), name="ck_maintenance_range"
            )
        ]


class MaintenanceScope(BaseModel):
    window = models.ForeignKey(MaintenanceWindow, on_delete=models.CASCADE, related_name="scopes")
    site = models.ForeignKey(
        Site, null=True, blank=True, on_delete=models.CASCADE, related_name="maintenance_scopes"
    )
    device = models.ForeignKey(
        Device, null=True, blank=True, on_delete=models.CASCADE, related_name="maintenance_scopes"
    )


class TrapEvent(BaseModel):
    organization = models.ForeignKey(
        Organization, null=True, blank=True, on_delete=models.SET_NULL, related_name="trap_events"
    )
    device = models.ForeignKey(
        Device, null=True, blank=True, on_delete=models.SET_NULL, related_name="trap_events"
    )
    source_ip = models.GenericIPAddressField(db_index=True)
    source_port = models.PositiveIntegerField(null=True, blank=True)
    version = models.CharField(max_length=20)
    trap_oid = models.CharField(max_length=255, db_index=True)
    enterprise_oid = models.CharField(max_length=255, blank=True)
    received_at = models.DateTimeField(db_index=True)
    observed_at = models.DateTimeField(null=True, blank=True)
    source_endpoint_id = models.UUIDField(null=True, blank=True)
    configuration_revision_id = models.UUIDField(null=True, blank=True)
    processing_status = models.CharField(max_length=20, default="RECEIVED", db_index=True)
    receiver_event_id = models.UUIDField(null=True, blank=True)
    receiver_event_digest = models.CharField(max_length=64, blank=True)
    varbinds = models.JSONField(default=list, blank=True)
    error_message = models.TextField(blank=True)

    class Meta:
        indexes = [
            models.Index(
                fields=("device", "source_endpoint_id", "trap_oid", "observed_at"),
                name="trap_evt_stream_observed_idx",
            )
        ]
        constraints = [
            models.UniqueConstraint(
                fields=("device", "receiver_event_id"),
                condition=Q(receiver_event_id__isnull=False),
                name="uq_trap_device_receiver_event",
            )
        ]


class MeasurementMonitor(ActiveModel):
    class Condition(models.TextChoices):
        MISSING = "MISSING", "Missing measurement"
        STALE = "STALE", "Stale measurement"
        COMMUNICATION = "COMMUNICATION", "Communication failure"
        STATE = "STATE", "Abnormal state"

    rule = models.OneToOneField(AlertRule, on_delete=models.PROTECT, related_name="monitor")
    condition = models.CharField(max_length=16, choices=Condition.choices)
    max_age_seconds = models.PositiveIntegerField()
    evaluation_interval = models.PositiveIntegerField()
    next_check_at = models.DateTimeField(db_index=True)
    abnormal_state = models.CharField(max_length=512, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(max_age_seconds__range=(1, 86400)), name="ck_monitor_freshness"
            ),
            models.CheckConstraint(
                condition=Q(evaluation_interval__range=(5, 3600)), name="ck_monitor_interval"
            ),
        ]
