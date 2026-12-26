from uuid import UUID

from apps.alerts.models import AlertInstance
from apps.alerts.services.derived_evaluation import SCHEME
from apps.alerts.services.interactive import apply_alert_transition
from apps.alerts.services.numeric_evaluation import ALERT_FEATURE
from apps.business.models import DerivedMetricValue
from apps.business.services.indicators import read_indicator
from apps.capabilities.effective import effective_capabilities
from apps.organizations.services.access import PermissionService, ResourceScope
from django.core.exceptions import PermissionDenied
from django.db import transaction


def _authorize_result(user, organization, alert, reference, *, site, location, write):
    try:
        result_id = UUID(reference)
    except (ValueError, TypeError, AttributeError) as exc:
        raise PermissionDenied from exc
    result = DerivedMetricValue.objects.select_related("formula", "derived_metric").get(
        organization=organization,
        derived_metric_id=alert.rule.derived_metric_id,
        public_id=result_id,
    )
    if (site and result.site_id != site.pk) or (alert.site_id and alert.site_id != result.site_id):
        raise PermissionDenied
    features = effective_capabilities(organization.tenant).features
    if ALERT_FEATURE not in features:
        raise PermissionDenied
    permissions = {"alerts.view_alertinstance", *features[ALERT_FEATURE]}
    if write:
        permissions.add("alerts.change_alertinstance")
    for permission in permissions:
        grants = PermissionService.grants(user, organization, permission)
        scope = ResourceScope.from_grants(grants, organization)
        if not scope.permits(site=result.site_id, location=location.pk if location else None):
            raise PermissionDenied
    return read_indicator(user, organization, result, site=site, location=location)


def get_derived_incident(user, organization, alert_id, *, site=None, location=None, write=False):
    incidents = AlertInstance.objects
    if write:
        incidents = incidents.select_for_update(of=("self",))
    alert = incidents.select_related("rule", "site").get(
        organization=organization,
        rule__organization=organization,
        rule__source_type="DERIVED_METRIC",
        public_id=alert_id,
        device__isnull=True,
        context__evaluator=SCHEME,
        context__ownership=str(organization.public_id),
    )
    # The recorded trigger and latest result can differ after automatic recovery.
    trigger = alert.occurrences.filter(occurrence_type="TRIGGERED").order_by("pk").first()
    if trigger is None:
        raise PermissionDenied
    origin, latest = trigger.details.get("result"), alert.context.get("last_result")
    for reference in (origin,) if origin == latest else (origin, latest):
        _authorize_result(
            user, organization, alert, reference, site=site, location=location, write=write
        )
    return alert


@transaction.atomic
def transition_derived_incident(user, organization, alert_id, *, site, location, action):
    alert = get_derived_incident(
        user, organization, alert_id, site=site, location=location, write=True
    )
    return apply_alert_transition(user, organization, alert, action)


def derived_incident_events(user, organization, alert_id, *, site, location):
    alert = get_derived_incident(user, organization, alert_id, site=site, location=location)
    rows = list(alert.occurrences.order_by("-occurred_at", "-pk")[:101])
    references = set()
    for row in rows[:100]:
        reference = row.details.get("result")
        if reference is not None:
            if not isinstance(reference, str):
                raise PermissionDenied
            references.add(reference)
    for reference in references:
        _authorize_result(
            user, organization, alert, reference, site=site, location=location, write=False
        )
    return rows
