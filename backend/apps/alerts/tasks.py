from apps.alerts.services.numeric_evaluation import evaluate_numeric_alert
from celery import shared_task


@shared_task(soft_time_limit=25, time_limit=30)
def evaluate_numeric_rule(tenant_id, rule_id):
    return evaluate_numeric_alert(tenant_id, rule_id)
