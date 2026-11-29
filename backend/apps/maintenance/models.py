from apps.alerts.models import MaintenanceWindow
from apps.common.models import ActiveModel, BaseModel
from apps.configuration.models import EquipmentAsset
from apps.organizations.models import Organization
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class MaintenancePlan(ActiveModel):
    asset = models.ForeignKey(EquipmentAsset, on_delete=models.PROTECT)
    code = models.CharField(max_length=64)
    title = models.CharField(max_length=180)
    interval_days = models.PositiveSmallIntegerField()
    anchor = models.DateTimeField()
    next_due_at = models.DateTimeField(db_index=True)
    checklist = models.JSONField(default=list, blank=True)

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

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("asset", "code"), name="uq_maintenance_plan_code"),
            models.CheckConstraint(
                condition=models.Q(interval_days__range=(1, 365)), name="ck_maintenance_interval"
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
