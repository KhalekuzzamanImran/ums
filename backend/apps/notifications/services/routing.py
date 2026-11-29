import hashlib
import re
from datetime import timedelta
from string import Template

from apps.alerts.models import AlertOccurrence, AlertSeverity, AlertStatus, MaintenanceWindow
from apps.capabilities.effective import feature_allows_device
from apps.notifications.models import (
    NotificationDelivery,
    NotificationPreference,
    NotificationRoute,
)
from apps.organizations.models import OrganizationMembership
from apps.organizations.services.access import PermissionService, ResourceScope
from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

FEATURE = "notifications.delivery"
SEVERITIES = tuple(AlertSeverity.values)
ALERT_EVENTS = {"TRIGGERED", "REPEATED", "ACKNOWLEDGED", "RESOLVED"}


class RoutingLimitExceeded(ValueError):
    pass


class RoutingConfigurationError(ValueError):
    pass


def _message(route, occurrence):
    alert = occurrence.alert
    if not route.template_id:
        return alert.title, alert.message
    template = route.template
    if (
        not template.is_active
        or template.organization_id not in (None, alert.organization_id)
        or template.event_type != occurrence.occurrence_type
    ):
        raise RoutingConfigurationError
    values = {
        "title": alert.title,
        "message": alert.message,
        "severity": alert.severity,
        "event": occurrence.occurrence_type,
    }
    rendered = []
    for value, cap in ((template.subject_template, 500), (template.body_template, 5000)):
        if len(value) > cap:
            raise RoutingConfigurationError
        pattern = Template(value)
        if not pattern.is_valid() or set(pattern.get_identifiers()) - values.keys():
            raise RoutingConfigurationError
        text = pattern.substitute(values)
        if len(text) > cap:
            raise RoutingConfigurationError
        rendered.append(text)
    return rendered


def _route_grants(route, user, alert):
    grants = PermissionService.memberships(user, alert.organization, alert.device.site).filter(
        role_id=route.recipient_role_id
    )
    return ResourceScope.from_grants(grants, alert.organization).permits(
        site=alert.site_id, location=alert.device.location_id
    )


def _route_authorizes(route, user, alert):
    if (
        not route.is_active
        or route.channel.organization_id != alert.organization_id
        or (route.site_id and route.site_id != alert.site_id)
        or (route.device_id and route.device_id != alert.device_id)
        or (route.location_id and route.location_id != alert.device.location_id)
    ):
        return False
    if route.recipient_group_id:
        group = route.recipient_group
        return (
            group.is_active
            and group.organization_id == alert.organization_id
            and group.members.filter(pk=user.pk).exists()
        )
    if route.recipient_role_id:
        return _route_grants(route, user, alert)
    return route.recipient_user_id == user.pk


def _route_users(route, organization):
    if route.recipient_group_id:
        if (
            route.recipient_group.organization_id != organization.pk
            or not route.recipient_group.is_active
        ):
            return []
        users = route.recipient_group.members.filter(is_active=True)
    elif route.recipient_role_id:
        members = OrganizationMembership.objects.filter(
            Q(organization=organization) | Q(tenant_id=organization.tenant_id),
            role_id=route.recipient_role_id,
            is_active=True,
        )
        users = get_user_model().objects.filter(pk__in=members.values("user_id"), is_active=True)
    else:
        return [route.recipient_user]
    users = list(users.order_by("pk")[:101])
    if len(users) > 100:
        raise RoutingLimitExceeded
    return users


def recipient_address(delivery):
    alert, user, channel = delivery.alert, delivery.recipient_user, delivery.channel
    device = alert.device
    organization = alert.organization
    if (
        user is None
        or device is None
        or not device.is_active
        or not device.site.is_active
        or alert.rule.organization_id != organization.pk
        or alert.site_id != device.site_id
        or channel.organization_id != organization.pk
        or (device.location_id and not device.location.is_active)
        or not feature_allows_device(
            user, organization, device, FEATURE, "alerts.view_alertinstance"
        )
    ):
        raise PermissionDenied("Recipient scope is unavailable.")
    if not feature_allows_device(
        user, organization, device, "alerts.monitoring", "alerts.view_alertinstance"
    ):
        raise PermissionDenied("Alert entitlement is unavailable.")
    if delivery.route_id and not _route_authorizes(delivery.route, user, alert):
        raise PermissionDenied("Recipient routing membership is unavailable.")
    # Web recipients can see data only while the alert's recorded ownership still
    # matches their current grants. Legacy alert rows lack this source evidence.
    scope = alert.context.get("ownership") if isinstance(alert.context, dict) else None
    if scope != {
        "observed_tenant_id": str(organization.tenant.public_id),
        "observed_organization_id": str(organization.public_id),
        "observed_site_id": str(device.site.public_id),
        "observed_location_id": str(device.location.public_id) if device.location_id else None,
    }:
        raise PermissionDenied("Alert evidence cannot be attributed to this recipient.")
    try:
        preference = NotificationPreference.objects.get(organization=organization, user=user)
    except ObjectDoesNotExist as exc:
        raise PermissionDenied("Recipient preferences are unavailable.") from exc
    if channel.channel_type == "WEB" and preference.web_enabled:
        return str(user.public_id)
    if channel.channel_type == "EMAIL" and preference.email_enabled:
        return user.email
    if (
        channel.channel_type == "SMS"
        and preference.sms_enabled
        and re.fullmatch(r"\+[1-9][0-9]{7,14}", preference.approved_sms_address)
    ):
        return preference.approved_sms_address
    raise PermissionDenied("Recipient channel is disabled.")


def delivery_address(delivery):
    if delivery.suppress_if_acknowledged and delivery.alert.status != AlertStatus.OPEN:
        raise PermissionDenied("Escalation canceled by alert state.")
    address = recipient_address(delivery)
    alert, now = delivery.alert, timezone.now()
    scopes = (
        Q(scopes__isnull=True)
        | Q(scopes__device__isnull=True, scopes__site_id=alert.site_id)
        | (
            Q(scopes__device_id=alert.device_id)
            & (Q(scopes__site__isnull=True) | Q(scopes__site_id=alert.site_id))
        )
    )
    if MaintenanceWindow.objects.filter(
        scopes,
        organization_id=alert.organization_id,
        is_active=True,
        suppress_notifications=True,
        starts_at__lte=now,
        ends_at__gt=now,
    ).exists():
        raise PermissionDenied("Notifications are suppressed during maintenance.")
    return address


@transaction.atomic
def enqueue_occurrence(tenant_id, occurrence_id):
    occurrence = AlertOccurrence.objects.select_related(
        "alert__device__site",
        "alert__device__location",
        "alert__organization__tenant",
        "alert__rule",
    ).get(
        public_id=occurrence_id,
        alert__organization__tenant__public_id=tenant_id,
        alert__organization__is_active=True,
        alert__organization__tenant__status="ACTIVE",
    )
    alert = occurrence.alert
    if (
        not alert.device_id
        or occurrence.occurrence_type not in ALERT_EVENTS
        or alert.severity not in SEVERITIES
        or (
            occurrence.occurrence_type == "REPEATED"
            and isinstance(occurrence.details, dict)
            and occurrence.details.get("notification_eligible") is False
        )
    ):
        return 0
    routes = list(
        NotificationRoute.objects.filter(
            Q(site__isnull=True) | Q(site_id=alert.site_id),
            Q(device__isnull=True) | Q(device_id=alert.device_id),
            Q(location__isnull=True) | Q(location_id=alert.device.location_id),
            channel__organization_id=alert.organization_id,
            channel__is_active=True,
            is_active=True,
            event_type=occurrence.occurrence_type,
            minimum_severity__in=SEVERITIES[: SEVERITIES.index(alert.severity) + 1],
            delay_seconds__lte=86400,
        )
        .select_related(
            "channel", "recipient_user", "recipient_group", "recipient_role", "template"
        )
        .order_by("delay_seconds", "pk")[:101]
    )
    if len(routes) > 100:
        raise RoutingLimitExceeded
    planned = {}
    scanned = 0
    for route in routes:
        subject, body = _message(route, occurrence)
        for user in _route_users(route, alert.organization):
            scanned += 1
            if scanned > 250:
                raise RoutingLimitExceeded
            key = hashlib.sha256(
                f"{occurrence.pk}:{route.channel_id}:{user.pk}".encode()
            ).hexdigest()
            if key in planned:
                continue
            delivery = NotificationDelivery(
                alert=alert,
                channel=route.channel,
                recipient_user=user,
                route=route,
                event_type=occurrence.occurrence_type,
                idempotency_key=key,
                subject=subject,
                body=body,
                scheduled_for=occurrence.occurred_at + timedelta(seconds=route.delay_seconds),
                suppress_if_acknowledged=route.suppress_if_acknowledged,
            )
            try:
                recipient_address(delivery)
            except PermissionDenied:
                continue
            planned[key] = delivery
    if len(planned) > 100:
        raise RoutingLimitExceeded
    created = 0
    for key, delivery in planned.items():
        _, added = NotificationDelivery.objects.get_or_create(
            idempotency_key=key,
            defaults={
                "alert": alert,
                "channel": delivery.channel,
                "recipient_user": delivery.recipient_user,
                "route": delivery.route,
                "event_type": delivery.event_type,
                "subject": delivery.subject,
                "body": delivery.body,
                "scheduled_for": delivery.scheduled_for,
                "suppress_if_acknowledged": delivery.suppress_if_acknowledged,
            },
        )
        created += int(added)
    return created
