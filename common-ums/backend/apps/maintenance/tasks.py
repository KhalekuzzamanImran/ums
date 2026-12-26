from apps.maintenance.models import MaintenancePlan
from apps.maintenance.services.orders import schedule_due_plan
from celery import shared_task
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone


@shared_task(soft_time_limit=50, time_limit=60)
def dispatch_due_maintenance():
    if not settings.MAINTENANCE_SCHEDULING_ENABLED:
        return 0
    now = timezone.now()
    due = list(
        MaintenancePlan.objects.filter(
            is_active=True,
            next_due_at__lte=now,
            asset__device__organization__is_active=True,
            asset__device__organization__tenant__status="ACTIVE",
        )
        .order_by("next_due_at", "pk")
        .values_list("asset__device__organization__tenant__public_id", "public_id")[:100]
    )
    count = 0
    for tenant_id, plan_id in due:
        try:
            order = schedule_due_plan(tenant_id, plan_id, now=now)
        except (MaintenancePlan.DoesNotExist, PermissionDenied, ValidationError):
            continue
        count += int(order is not None)
    return count
