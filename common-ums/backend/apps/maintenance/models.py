from apps.alerts.models import MaintenanceWindow
from apps.common.models import ActiveModel, BaseModel
from apps.configuration.models import EquipmentAsset
from apps.organizations.models import Organization
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class MaintenancePlan(ActiveModel):
    class TriggerType(models.TextChoices):
        TIME = "TIME", "Time"
        RUNTIME = "RUNTIME", "Runtime"

    asset = models.ForeignKey(EquipmentAsset, on_delete=models.PROTECT)
    code = models.CharField(max_length=64)
    title = models.CharField(max_length=180)
    trigger_type = models.CharField(max_length=10, choices=TriggerType.choices, default="TIME")
    interval_days = models.PositiveSmallIntegerField(null=True, blank=True)
    anchor = models.DateTimeField()
    next_due_at = models.DateTimeField(db_index=True)
    checklist = models.JSONField(default=list, blank=True)
    runtime_role = models.CharField(max_length=64, blank=True)
    runtime_threshold = models.DecimalField(max_digits=20, decimal_places=6, null=True, blank=True)
    runtime_max_age_seconds = models.PositiveIntegerField(null=True, blank=True)
    runtime_max_gap_seconds = models.PositiveIntegerField(null=True, blank=True)
    runtime_modulus = models.DecimalField(max_digits=24, decimal_places=8, null=True, blank=True)
    runtime_wrap_band = models.DecimalField(max_digits=24, decimal_places=8, null=True, blank=True)
    runtime_baseline_at = models.DateTimeField(null=True, blank=True)
    runtime_baseline_value = models.DecimalField(
        max_digits=30, decimal_places=12, null=True, blank=True
    )
    runtime_accumulated = models.DecimalField(max_digits=20, decimal_places=6, default=0)
    runtime_last_observed_at = models.DateTimeField(null=True, blank=True)
    evaluation_actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="runtime_maintenance_plans",
    )

    def clean(self):
        if (
            not isinstance(self.checklist, list)
            or len(self.checklist) > 20
            or any(
                not isinstance(item, str) or not 1 <= len(item.strip()) <= 180
                for item in self.checklist
            )
        ):
            raise ValidationError({"checklist": "Use up to twenty nonempty task labels."})
        if self.trigger_type == self.TriggerType.TIME:
            if not (self.interval_days and 1 <= self.interval_days <= 365):
                raise ValidationError({"interval_days": "Time plans need a 1 to 365 day interval."})
            if self.runtime_role or self.runtime_threshold is not None or self.evaluation_actor_id:
                raise ValidationError("Time plans cannot declare runtime settings.")
        elif self.trigger_type == self.TriggerType.RUNTIME:
            if (
                self.interval_days is not None
                or not self.runtime_role
                or self.runtime_threshold is None
                or self.runtime_threshold <= 0
                or not self.runtime_max_age_seconds
                or not 1 <= self.runtime_max_age_seconds <= 86400
                or not self.runtime_max_gap_seconds
                or not 1 <= self.runtime_max_gap_seconds <= 86400
                or self.runtime_baseline_at is None
                or self.runtime_baseline_value is None
                or self.evaluation_actor_id is None
            ):
                raise ValidationError(
                    "Runtime plans need a scoped role, baseline, actor and limits."
                )
        else:
            raise ValidationError({"trigger_type": "Choose TIME or RUNTIME."})

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("asset", "code"), name="uq_maintenance_plan_code"),
            models.CheckConstraint(
                condition=(
                    models.Q(trigger_type="TIME", interval_days__range=(1, 365))
                    | models.Q(trigger_type="RUNTIME", interval_days__isnull=True)
                ),
                name="ck_maintenance_interval",
            ),
        ]


class WorkOrderStatus(models.TextChoices):
    OPEN = "OPEN", "Open"
    IN_PROGRESS = "IN_PROGRESS", "In progress"
    COMPLETED = "COMPLETED", "Completed"
    CANCELED = "CANCELED", "Canceled"


class WorkOrderPriority(models.TextChoices):
    LOW = "LOW", "Low"
    NORMAL = "NORMAL", "Normal"
    HIGH = "HIGH", "High"
    CRITICAL = "CRITICAL", "Critical"


class WorkOrder(BaseModel):
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    asset = models.ForeignKey(EquipmentAsset, on_delete=models.PROTECT)
    plan = models.ForeignKey(MaintenancePlan, null=True, blank=True, on_delete=models.PROTECT)
    title = models.CharField(max_length=180)
    scope = models.JSONField()
    priority = models.CharField(
        max_length=12, choices=WorkOrderPriority.choices, default=WorkOrderPriority.NORMAL
    )
    status = models.CharField(
        max_length=12, choices=WorkOrderStatus.choices, default=WorkOrderStatus.OPEN
    )
    due_at = models.DateTimeField()
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT
    )
    maintenance_window = models.OneToOneField(
        MaintenanceWindow, null=True, blank=True, on_delete=models.PROTECT
    )

    class Meta:
        indexes = [models.Index(fields=("organization", "status", "due_at"))]
        constraints = [
            models.UniqueConstraint(
                fields=("plan", "due_at"),
                condition=models.Q(plan__isnull=False),
                name="uq_maintenance_scheduled_occurrence",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=WorkOrderStatus.values), name="ck_workorder_status"
            ),
        ]


class WorkOrderTask(BaseModel):
    work_order = models.ForeignKey(WorkOrder, related_name="tasks", on_delete=models.PROTECT)
    number = models.PositiveSmallIntegerField()
    label = models.CharField(max_length=180)
    completed_at = models.DateTimeField(null=True)
    completed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("work_order", "number"), name="uq_maintenance_task_number"
            )
        ]


class WorkOrderLog(BaseModel):
    work_order = models.ForeignKey(WorkOrder, related_name="logs", on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)
    action = models.CharField(max_length=24)
    detail = models.CharField(max_length=1000, blank=True)
