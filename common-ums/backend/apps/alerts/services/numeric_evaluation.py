import operator
from datetime import timedelta
from decimal import Decimal

from apps.alerts.models import AlertInstance, AlertRule, AlertStatus, MaintenanceWindow
from apps.alerts.services.lifecycle import AlertLifecycleService
from apps.business.services.counters import finite_decimal
from apps.capabilities.effective import effective_capabilities
from apps.devices.models import Device
from apps.telemetry.models import LatestNumericTelemetry, NumericTelemetry, QualityCode
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

ALERT_FEATURE = "alerts.monitoring"
COMPARISONS = {
    "GT": operator.gt,
    "GTE": operator.ge,
    "LT": operator.lt,
    "LTE": operator.le,
    "EQ": operator.eq,
    "NE": operator.ne,
}
SCHEME = "numeric-threshold.v1"
MAX_ROWS = 5000


def _policy(rule):
    metric = rule.device_model_metric
    metadata = metric.metadata if isinstance(metric.metadata, dict) else {}
    freshness = metadata.get("alert_max_age_seconds")
    gap = metadata.get("alert_max_gap_seconds")
    if (
        metric.metric.value_type != "NUMERIC"
        or rule.operator not in COMPARISONS
        or rule.clear_operator not in COMPARISONS
        or rule.threshold_value is None
        or rule.clear_threshold_value is None
        or type(freshness) is not int
        or not 1 <= freshness <= 86400
        or not 0 <= rule.duration_seconds <= 86400
        or not 0 <= rule.clear_duration_seconds <= 86400
        or (
            (rule.duration_seconds or rule.clear_duration_seconds)
            and (type(gap) is not int or not 1 <= gap <= 86400)
        )
    ):
        raise ValueError("Configure a numeric threshold, clear boundary and bounded timing.")
    if rule.operator in ("GT", "GTE"):
        compatible = (
            rule.clear_operator in ("LT", "LTE")
            and rule.clear_threshold_value < rule.threshold_value
        )
    elif rule.operator in ("LT", "LTE"):
        compatible = (
            rule.clear_operator in ("GT", "GTE")
            and rule.clear_threshold_value > rule.threshold_value
        )
    else:
        complementary = {rule.operator, rule.clear_operator} == {"EQ", "NE"}
        compatible = complementary and rule.clear_threshold_value == rule.threshold_value
    if not compatible:
        raise ValueError(
            "Use a distinct hysteresis band or complementary equality conditions "
            "at the same threshold."
        )
    duration = rule.duration_seconds or rule.clear_duration_seconds
    return timedelta(seconds=freshness), timedelta(seconds=gap if duration else 0)


def _observation_scope(organization, device):
    return {
        "observed_tenant_id": organization.tenant.public_id,
        "observed_organization_id": organization.public_id,
        "observed_site_id": device.site.public_id,
        "observed_location_id": device.location.public_id if device.location_id else None,
    }


def _context(scope):
    return {key: str(value) if value else None for key, value in scope.items()}


def _suppressed(organization, device, now):
    scopes = (
        Q(scopes__isnull=True)
        | Q(scopes__device__isnull=True, scopes__site=device.site)
        | (Q(scopes__device=device) & (Q(scopes__site__isnull=True) | Q(scopes__site=device.site)))
    )
    return MaintenanceWindow.objects.filter(
        scopes,
        organization=organization,
        suppress_alerts=True,
        is_active=True,
        starts_at__lte=now,
        ends_at__gt=now,
    ).exists()


def _condition_continuous(
    latest, *, device, measurement, scope, comparison, boundary, duration, gap
):
    if not COMPARISONS[comparison](finite_decimal(latest.value), boundary):
        return False
    if not duration:
        return True
    start = latest.observed_at - timedelta(seconds=duration)
    history = NumericTelemetry.objects.filter(
        device=device, device_model_metric=measurement, **scope
    )
    baseline = list(history.filter(observed_at__lte=start).order_by("-observed_at", "-id")[:2])
    if (
        not baseline
        or start - baseline[0].observed_at > gap
        or (len(baseline) > 1 and baseline[0].observed_at == baseline[1].observed_at)
    ):
        return False
    readings = list(
        history.filter(observed_at__gt=start, observed_at__lte=latest.observed_at).order_by(
            "observed_at", "id"
        )[: MAX_ROWS + 1]
    )
    if not readings or len(readings) > MAX_ROWS or readings[-1].observed_at != latest.observed_at:
        return False
    compare = COMPARISONS[comparison]
    previous = None
    for row in (baseline[0], *readings):
        if (
            row.quality != QualityCode.GOOD
            or not compare(finite_decimal(row.value), boundary)
            or (previous and not timedelta(0) < row.observed_at - previous <= gap)
        ):
            return False
        previous = row.observed_at
    return True


@transaction.atomic
def evaluate_numeric_alert(tenant_id, rule_id):
    rule = (
        AlertRule.objects.select_for_update(of=("self",))
        .select_related(
            "organization__tenant",
            "device__site",
            "device__location",
            "device_model_metric__metric",
        )
        .get(
            public_id=rule_id,
            source_type="TELEMETRY",
            is_active=True,
            organization__is_active=True,
            organization__tenant__public_id=tenant_id,
            organization__tenant__status="ACTIVE",
            device__isnull=False,
            device_model_metric__is_active=True,
            device_model_metric__metric__is_active=True,
        )
    )
    organization = rule.organization
    device = (
        Device.objects.select_for_update(of=("self",))
        .select_related("site", "location")
        .get(pk=rule.device_id)
    )
    if (
        device.organization_id != organization.pk
        or device.site.organization_id != organization.pk
        or not (device.is_active and device.site.is_active)
        or (
            device.location_id
            and (device.location.site_id != device.site_id or not device.location.is_active)
        )
        or (rule.site_id and rule.site_id != device.site_id)
        or rule.device_model_metric.device_model_id != device.device_model_id
        or ALERT_FEATURE not in effective_capabilities(organization.tenant).features
    ):
        raise PermissionDenied("Alert rule is outside the available scope.")
    freshness, gap = _policy(rule)
    now = timezone.now()
    scope = _observation_scope(organization, device)
    latest = LatestNumericTelemetry.objects.filter(
        device=device, device_model_metric=rule.device_model_metric, **scope
    ).first()
    if (
        latest is None
        or not timedelta(0) <= now - latest.observed_at <= freshness
        or latest.quality != QualityCode.GOOD
    ):
        return "UNAVAILABLE"
    if _suppressed(organization, device, now):
        return "SUPPRESSED"

    key = AlertLifecycleService.dedup_key(rule.pk, device.pk)
    previous = (
        AlertInstance.objects.select_for_update()
        .filter(rule=rule, dedup_key=key)
        .order_by("-pk")
        .first()
    )
    if previous and (
        previous.organization_id != organization.pk
        or previous.device_id != device.pk
        or previous.site_id != device.site_id
    ):
        raise PermissionDenied("Existing alert belongs to a different observation scope.")
    active = previous and previous.status in (AlertStatus.OPEN, AlertStatus.ACKNOWLEDGED)
    if previous and previous.context.get("evaluator") == SCHEME:
        if previous.context.get("ownership") != _context(scope):
            raise PermissionDenied("Existing alert belongs to a different observation scope.")
        if previous.context.get("last_observation", "") >= latest.observed_at.isoformat():
            return "UNCHANGED"
    elif active:
        raise PermissionDenied("An active occurrence already exists outside this evaluator.")
    if previous and previous.resolved_at and latest.observed_at <= previous.resolved_at:
        return "UNCHANGED"
    comparison = rule.clear_operator if active else rule.operator
    boundary = rule.clear_threshold_value if active else rule.threshold_value
    duration = rule.clear_duration_seconds if active else rule.duration_seconds
    try:
        matched = _condition_continuous(
            latest,
            device=device,
            measurement=rule.device_model_metric,
            scope=scope,
            comparison=comparison,
            boundary=boundary,
            duration=duration,
            gap=gap,
        )
    except ValueError:
        return "UNAVAILABLE"
    if not matched:
        return "UNCHANGED"
    context = {
        "evaluator": SCHEME,
        "ownership": _context(scope),
        "last_observation": latest.observed_at.isoformat(),
        "metric": str(rule.device_model_metric.public_id),
    }
    if active:
        AlertLifecycleService.resolve(previous)
        AlertInstance.objects.filter(pk=previous.pk).update(context=context)
        return "RECOVERED"

    value = finite_decimal(latest.value)
    if abs(value) >= Decimal(10) ** 18:
        return "UNAVAILABLE"
    AlertLifecycleService.trigger(
        rule,
        device=device,
        title=rule.name,
        message="Configured numeric threshold reached.",
        numeric_value=value,
        context=context,
    )
    return "OPENED"
