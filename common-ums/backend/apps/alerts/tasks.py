from datetime import timedelta

from apps.alerts.services.numeric_evaluation import evaluate_numeric_alert
from celery import shared_task


@shared_task(soft_time_limit=25, time_limit=30)
def evaluate_numeric_rule(tenant_id, rule_id):
    return evaluate_numeric_alert(tenant_id, rule_id)


@shared_task(soft_time_limit=45, time_limit=55)
def evaluate_derived_indicator_alert(tenant_id, rule_id):
    """Evaluate a derived alert under its configured, active tenant identity."""
    from apps.alerts.services.derived_evaluation import evaluate_derived_alert

    return evaluate_derived_alert(tenant_id, rule_id)


@shared_task(soft_time_limit=25, time_limit=30)
def dispatch_derived_indicator_alerts():
    from apps.alerts.models import AlertRule
    from django.conf import settings
    from django.db import transaction
    from django.db.models import Q
    from django.utils import timezone

    if not settings.ALERT_MONITORING_ENABLED:
        return 0
    now = timezone.now()
    with transaction.atomic():
        due = list(
            AlertRule.objects.select_for_update(skip_locked=True, of=("self",))
            .filter(
                source_type="DERIVED_METRIC",
                is_active=True,
                organization__is_active=True,
                organization__tenant__status="ACTIVE",
                evaluation_actor__is_active=True,
            )
            .select_related("organization__tenant")
            .filter(Q(next_evaluation_at__isnull=True) | Q(next_evaluation_at__lte=now))
            .order_by("next_evaluation_at", "pk")[:100]
        )
        for rule in due:
            rule.next_evaluation_at = now + timedelta(seconds=rule.evaluation_interval_seconds)
            rule.save(update_fields=["next_evaluation_at", "updated_at"])
            tenant_id = str(rule.organization.tenant.public_id)
            rule_id = str(rule.public_id)
            transaction.on_commit(
                lambda tenant_id=tenant_id, rule_id=rule_id: evaluate_derived_indicator_alert.delay(
                    tenant_id, rule_id
                )
            )
    return len(due)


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
