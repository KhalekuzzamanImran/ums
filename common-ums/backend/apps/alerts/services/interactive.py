from apps.alerts.models import AlertInstance, AlertStatus
from apps.alerts.services.lifecycle import AlertLifecycleService
from apps.alerts.services.numeric_evaluation import (
    ALERT_FEATURE,
    SCHEME,
    _context,
    _observation_scope,
)
from apps.audit.services.writer import AuditWriter
from apps.capabilities.effective import feature_allows_device
from django.core.exceptions import PermissionDenied
from django.db import transaction


class AlertTransitionError(ValueError):
    pass


def get_numeric_alert(
    user, organization, alert_id, *, site, location, write=False, schemes=(SCHEME,)
):
    query = AlertInstance.objects
    if write:
        query = query.select_for_update(of=("self",))
    alert = query.select_related("device__site", "device__location", "rule").get(
        public_id=alert_id,
        organization=organization,
        context__evaluator__in=schemes,
        device__isnull=False,
    )
    device = alert.device
    if (
        alert.rule.organization_id != organization.pk
        or not (device.is_active and device.site.is_active)
        or (device.location_id and not device.location.is_active)
        or alert.site_id != device.site_id
        or (site and site.pk != device.site_id)
        or (location and location.pk != device.location_id)
        or alert.context.get("ownership") != _context(_observation_scope(organization, device))
        or not feature_allows_device(
            user, organization, device, ALERT_FEATURE, "alerts.view_alertinstance"
        )
        or (
            write
            and not feature_allows_device(
                user,
                organization,
                device,
                ALERT_FEATURE,
                "alerts.change_alertinstance",
            )
        )
    ):
        raise PermissionDenied
    return alert


@transaction.atomic
def transition_numeric_alert(
    user, organization, alert_id, *, site, location, action, schemes=(SCHEME,)
):
    alert = get_numeric_alert(
        user, organization, alert_id, site=site, location=location, write=True, schemes=schemes
    )
    return apply_alert_transition(user, organization, alert, action)


def apply_alert_transition(user, organization, alert, action):
    if action == "acknowledge" and alert.status == AlertStatus.ACKNOWLEDGED:
        return alert
    if action == "resolve" and alert.status == AlertStatus.RESOLVED:
        return alert
    if action not in ("acknowledge", "resolve") or alert.status not in (
        AlertStatus.OPEN,
        AlertStatus.ACKNOWLEDGED,
    ):
        raise AlertTransitionError("This alert cannot make the requested transition.")
    updated = (
        AlertLifecycleService.acknowledge(alert, user)
        if action == "acknowledge"
        else AlertLifecycleService.resolve(alert)
    )
    AuditWriter.write(
        category="ALERTS",
        action=action.upper(),
        actor_user=user,
        organization=organization,
        object_type="AlertInstance",
        object_id=str(updated.public_id),
    )
    return updated
