from datetime import timedelta

from apps.alerts.models import AlertInstance, AlertRule, AlertStatus, MaintenanceWindow
from apps.alerts.services.lifecycle import AlertLifecycleService
from apps.alerts.services.numeric_evaluation import ALERT_FEATURE, COMPARISONS
from apps.business.models import CalculationQuality, DerivedMetricValue
from apps.business.services.counters import finite_decimal
from apps.business.services.indicators import read_indicator
from apps.capabilities.effective import effective_capabilities
from apps.organizations.models import Organization
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

SCHEME = "derived-indicator-alert.v1"
MAX_DURATION_RESULTS = 500


def _suppressed(organization, site, now):
    scopes = Q(scopes__isnull=True)
    if site is not None:
        scopes |= Q(scopes__site=site, scopes__device__isnull=True)
    return MaintenanceWindow.objects.filter(
        scopes,
        organization=organization,
        suppress_alerts=True,
        is_active=True,
        starts_at__lte=now,
        ends_at__gt=now,
    ).exists()


def _matches(value, comparison, boundary):
    if comparison not in COMPARISONS or boundary is None:
        raise ValueError("Configure supported numeric trigger and clear conditions.")
    return COMPARISONS[comparison](value, boundary)


def _validate_rule(rule):
    if (
        rule.source_type != "DERIVED_METRIC"
        or rule.derived_metric_id is None
        or rule.device_id is not None
        or rule.device_model_metric_id is not None
        or rule.operator not in COMPARISONS
        or rule.clear_operator not in COMPARISONS
        or rule.threshold_value is None
        or rule.clear_threshold_value is None
        or type(rule.max_age_seconds) is not int
        or not 1 <= rule.max_age_seconds <= 86400
        or rule.evaluation_actor_id is None
        or type(rule.evaluation_interval_seconds) is not int
        or not 5 <= rule.evaluation_interval_seconds <= 3600
        or type(rule.duration_seconds) is not int
        or not 0 <= rule.duration_seconds <= 86400
        or type(rule.clear_duration_seconds) is not int
        or not 0 <= rule.clear_duration_seconds <= 86400
    ):
        raise ValueError("Configure a bounded derived indicator alert rule.")
    if rule.operator in ("GT", "GTE"):
        compatible = rule.clear_operator in ("LT", "LTE") and (
            rule.clear_threshold_value < rule.threshold_value
        )
    elif rule.operator in ("LT", "LTE"):
        compatible = rule.clear_operator in ("GT", "GTE") and (
            rule.clear_threshold_value > rule.threshold_value
        )
    else:
        compatible = {rule.operator, rule.clear_operator} == {
            "EQ",
            "NE",
        } and rule.clear_threshold_value == rule.threshold_value
    if not compatible:
        raise ValueError("Use a hysteresis band or complementary equality conditions.")


def _continuous(results, *, comparison, boundary, duration):
    if not results:
        return False
    latest = results[-1]
    if not _matches(finite_decimal(latest.value), comparison, boundary):
        return False
    if duration == 0:
        return True
    start = latest.period_end - timedelta(seconds=duration)
    relevant = [result for result in results if result.period_end > start]
    if (
        not relevant
        or relevant[0].period_start > start
        or relevant[-1].period_end != latest.period_end
    ):
        return False
    previous_end = relevant[0].period_start
    for result in relevant:
        if (
            result.quality != CalculationQuality.GOOD
            or result.value is None
            or result.period_start != previous_end
            or not _matches(finite_decimal(result.value), comparison, boundary)
        ):
            return False
        previous_end = result.period_end
    return relevant[0].period_start <= start


@transaction.atomic
def evaluate_derived_alert(tenant_id, rule_id, *, now=None):
    if not settings.ALERT_MONITORING_ENABLED:
        return "DISABLED"
    now = now or timezone.now()
    rule = (
        AlertRule.objects.select_for_update(of=("self",))
        .select_related(
            "organization__tenant",
            "site",
            "derived_metric__organization__tenant",
            "evaluation_actor",
        )
        .get(
            public_id=rule_id,
            source_type="DERIVED_METRIC",
            is_active=True,
            organization__is_active=True,
            organization__tenant__public_id=tenant_id,
            organization__tenant__status="ACTIVE",
            derived_metric__is_active=True,
            derived_metric__organization__tenant__public_id=tenant_id,
        )
    )
    organization = Organization.objects.get(
        pk=rule.organization_id,
        tenant__public_id=tenant_id,
        tenant__status="ACTIVE",
        is_active=True,
    )
    user = rule.evaluation_actor
    if user is None or not user.is_active:
        raise PermissionDenied("The derived alert evaluation identity is unavailable.")
    if (
        rule.derived_metric.organization_id != organization.pk
        or (rule.site_id and rule.site.organization_id != organization.pk)
        or ALERT_FEATURE not in effective_capabilities(organization.tenant).features
    ):
        raise PermissionDenied("Derived alert is outside the active tenant scope.")
    _validate_rule(rule)

    key = AlertLifecycleService.dedup_key(rule.pk)
    previous = (
        AlertInstance.objects.select_for_update()
        .filter(rule=rule, dedup_key=key)
        .order_by("-pk")
        .first()
    )
    if previous and previous.organization_id != organization.pk:
        raise PermissionDenied("Existing alert belongs to another organization.")
    active = previous and previous.status in (AlertStatus.OPEN, AlertStatus.ACKNOWLEDGED)
    latest = (
        DerivedMetricValue.objects.filter(
            organization=organization,
            derived_metric=rule.derived_metric,
            formula__status="ACTIVE",
            formula__derived_metric=rule.derived_metric,
            period_end__lte=now,
        )
        .select_related("formula", "derived_metric")
        .order_by("-period_end", "-pk")
        .first()
    )
    if latest is None:
        return "UNAVAILABLE"
    # Revalidate source grants even for stale or incomplete outputs. Those results
    # are not actionable, but policy revocation must take effect immediately.
    read_indicator(user, organization, latest, site=rule.site)
    if (
        latest.quality != CalculationQuality.GOOD
        or latest.value is None
        or latest.period_start >= latest.period_end
        or latest.period_end < now - timedelta(seconds=rule.max_age_seconds)
        or (rule.site_id and latest.site_id != rule.site_id)
    ):
        return "UNAVAILABLE"
    duplicate_result = False
    if previous and previous.context.get("evaluator") == SCHEME:
        if previous.context.get("ownership") != str(organization.public_id):
            raise PermissionDenied("Existing alert has different tenant provenance.")
        duplicate_result = previous.context.get("last_result") == str(latest.public_id)
        if previous.context.get("last_period_end", "") >= latest.period_end.isoformat():
            duplicate_result = True
    elif active:
        raise PermissionDenied("An active occurrence exists outside this evaluator.")
    duration = rule.clear_duration_seconds if active else rule.duration_seconds
    comparison = rule.clear_operator if active else rule.operator
    boundary = rule.clear_threshold_value if active else rule.threshold_value
    rows = list(
        DerivedMetricValue.objects.filter(
            organization=organization,
            derived_metric=rule.derived_metric,
            formula=latest.formula,
            period_end__lte=latest.period_end,
            period_end__gte=latest.period_end - timedelta(seconds=duration),
        )
        .select_related("formula", "derived_metric")
        .order_by("period_end", "pk")[: MAX_DURATION_RESULTS + 1]
    )
    if len(rows) > MAX_DURATION_RESULTS:
        return "UNAVAILABLE"
    for result in rows:
        if (
            result.quality != CalculationQuality.GOOD
            or result.value is None
            or (rule.site_id and result.site_id != rule.site_id)
        ):
            return "UNAVAILABLE"
        # Recheck every source grant and the recorded immutable input provenance at use time.
        read_indicator(user, organization, result, site=rule.site)

    if duplicate_result:
        return "UNCHANGED"
    if _suppressed(organization, latest.site, now):
        return "SUPPRESSED"

    if not _continuous(rows, comparison=comparison, boundary=boundary, duration=duration):
        return "UNCHANGED"
    context = {
        "evaluator": SCHEME,
        "ownership": str(organization.public_id),
        "last_result": str(latest.public_id),
        "last_period_end": latest.period_end.isoformat(),
        "formula": str(latest.formula.public_id),
        "derived_metric": str(rule.derived_metric.public_id),
    }
    value = finite_decimal(latest.value)
    if active:
        AlertLifecycleService.resolve(previous, details={"result": str(latest.public_id)})
        AlertInstance.objects.filter(pk=previous.pk).update(context=context)
        return "RECOVERED"
    AlertLifecycleService.trigger(
        rule,
        title=rule.name,
        message="Configured derived indicator condition reached.",
        numeric_value=value,
        context=context,
        occurrence_details={"result": str(latest.public_id)},
    )
    return "OPENED"
