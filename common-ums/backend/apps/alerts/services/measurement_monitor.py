from datetime import timedelta

from apps.alerts.models import AlertInstance, AlertRule, AlertStatus, MeasurementMonitor
from apps.alerts.services.lifecycle import AlertLifecycleService
from apps.alerts.services.numeric_evaluation import (
    ALERT_FEATURE,
    _context,
    _observation_scope,
    _suppressed,
)
from apps.capabilities.effective import effective_capabilities
from apps.devices.models import Device
from apps.telemetry.models import LatestNumericTelemetry, LatestStateTelemetry, QualityCode
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

MONITOR_SCHEME = "measurement-monitor.v1"
MODELS = {"NUMERIC": LatestNumericTelemetry, "STATE": LatestStateTelemetry}
COMM_FAILURES = {QualityCode.TIMEOUT, QualityCode.COMMUNICATION_ERROR}


def monitor_condition(monitor, observation, now):
    limit = timedelta(seconds=monitor.max_age_seconds)
    if observation is None:
        if monitor.condition == MeasurementMonitor.Condition.MISSING:
            return True if now - monitor.created_at >= limit else None
        return None
    age = now - observation.observed_at
    if age < timedelta(0):
        return None
    if monitor.condition == MeasurementMonitor.Condition.MISSING:
        return False
    if monitor.condition == MeasurementMonitor.Condition.STALE:
        return age > limit
    if age > limit:
        return None
    if monitor.condition == MeasurementMonitor.Condition.COMMUNICATION:
        if observation.quality in COMM_FAILURES:
            return True
        return False if observation.quality == QualityCode.GOOD else None
    if (
        monitor.condition == MeasurementMonitor.Condition.STATE
        and observation.quality == QualityCode.GOOD
    ):
        return observation.value == monitor.abnormal_state
    return None


@transaction.atomic
def evaluate_measurement_monitor(tenant_id, monitor_id, *, now=None):
    now = now or timezone.now()
    monitor = MeasurementMonitor.objects.select_for_update(of=("self",)).get(
        public_id=monitor_id,
        is_active=True,
        rule__organization__tenant__public_id=tenant_id,
        rule__organization__tenant__status="ACTIVE",
        rule__organization__is_active=True,
    )
    if monitor.next_check_at > now:
        return "NOT_DUE"
    rule = (
        AlertRule.objects.select_for_update(of=("self",))
        .select_related("organization__tenant", "device_model_metric__metric")
        .get(
            pk=monitor.rule_id,
            source_type="DEVICE_HEALTH",
            is_active=True,
            device__isnull=False,
            device_model_metric__is_active=True,
            device_model_metric__metric__is_active=True,
        )
    )
    device = (
        Device.objects.select_for_update(of=("self",))
        .select_related("site", "location")
        .get(pk=rule.device_id)
    )
    organization, metric = rule.organization, rule.device_model_metric
    if (
        device.organization_id != organization.pk
        or device.site.organization_id != organization.pk
        or not (device.is_active and device.site.is_active)
        or (
            device.location_id
            and (device.location.site_id != device.site_id or not device.location.is_active)
        )
        or (rule.site_id and rule.site_id != device.site_id)
        or metric.device_model_id != device.device_model_id
        or ALERT_FEATURE not in effective_capabilities(organization.tenant).features
    ):
        raise PermissionDenied("Monitor is outside the available scope.")
    model = MODELS.get(metric.metric.value_type)
    if (
        model is None
        or monitor.condition not in MeasurementMonitor.Condition.values
        or (
            monitor.condition == "STATE"
            and (model is not LatestStateTelemetry or not monitor.abnormal_state)
        )
        or (monitor.condition != "STATE" and monitor.abnormal_state)
    ):
        raise ValueError("The configured measurement and monitor condition are incompatible.")
    monitor.next_check_at = now + timedelta(seconds=monitor.evaluation_interval)
    monitor.save(update_fields=["next_check_at", "updated_at"])
    if _suppressed(organization, device, now):
        return "SUPPRESSED"

    scope = _observation_scope(organization, device)
    latest = model.objects.filter(device=device, device_model_metric=metric, **scope).first()
    triggered = monitor_condition(monitor, latest, now)
    if triggered is None:
        return "UNAVAILABLE"
    key = AlertLifecycleService.dedup_key(rule.pk, device.pk)
    previous = (
        AlertInstance.objects.select_for_update()
        .filter(rule=rule, dedup_key=key)
        .order_by("-pk")
        .first()
    )
    if previous and (
        previous.organization_id != organization.pk
        or previous.site_id != device.site_id
        or previous.device_id != device.pk
        or previous.context.get("ownership") != _context(scope)
        or previous.context.get("evaluator") != MONITOR_SCHEME
    ):
        raise PermissionDenied("Existing alert has different provenance.")
    active = previous and previous.status in (AlertStatus.OPEN, AlertStatus.ACKNOWLEDGED)
    sample = latest.observed_at.isoformat() if latest else None
    if triggered and not active:
        if (
            previous
            and previous.context.get("last_observation") == sample
            and not (previous.context.get("auto_recovered") and monitor.condition == "STALE")
        ):
            return "UNCHANGED"
        AlertLifecycleService.trigger(
            rule,
            device=device,
            title=rule.name,
            message=f"Measurement monitor detected {monitor.get_condition_display().lower()}.",
            context={
                "evaluator": MONITOR_SCHEME,
                "ownership": _context(scope),
                "last_observation": sample,
                "metric": str(metric.public_id),
            },
        )
        return "OPENED"
    if active and not triggered:
        AlertLifecycleService.resolve(previous)
        # Pin the evidence that cleared the alert so replay cannot reopen it.
        previous.context = {**previous.context, "last_observation": sample, "auto_recovered": True}
        previous.save(update_fields=["context", "updated_at"])
        return "RECOVERED"
    return "UNCHANGED"
