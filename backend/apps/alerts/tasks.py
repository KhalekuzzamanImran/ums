from apps.alerts.services.numeric_evaluation import evaluate_numeric_alert
from celery import shared_task


@shared_task(soft_time_limit=25, time_limit=30)
def evaluate_numeric_rule(tenant_id, rule_id):
    return evaluate_numeric_alert(tenant_id, rule_id)


@shared_task(soft_time_limit=50, time_limit=60)
def dispatch_measurement_monitors():
    from apps.alerts.models import AlertRule, MeasurementMonitor
    from apps.alerts.services.measurement_monitor import evaluate_measurement_monitor
    from django.conf import settings
    from django.core.exceptions import PermissionDenied
    from django.utils import timezone

    if not settings.ALERT_MONITORING_ENABLED:
        return 0
    now = timezone.now()
    due = list(
        MeasurementMonitor.objects.filter(
            is_active=True,
            rule__is_active=True,
            next_check_at__lte=now,
            rule__organization__tenant__status="ACTIVE",
        )
        .order_by("next_check_at", "pk")
        .values_list("rule__organization__tenant__public_id", "public_id")[:100]
    )
    count = 0
    for tenant_id, monitor_id in due:
        try:
            evaluate_measurement_monitor(tenant_id, monitor_id, now=now)
        except (
            MeasurementMonitor.DoesNotExist,
            AlertRule.DoesNotExist,
            PermissionDenied,
            ValueError,
        ):
            continue
        count += 1
    return count
