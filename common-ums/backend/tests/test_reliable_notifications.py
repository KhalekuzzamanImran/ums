from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from apps.alerts.models import AlertInstance, AlertOccurrence, AlertRule
from apps.capabilities.services import configure_tenant, publish_catalog
from apps.licensing.entitlements import LicenseEvaluation
from apps.licensing.verification import VerifiedLicense
from apps.notifications.models import (
    NotificationChannel,
    NotificationDelivery,
    NotificationPreference,
    NotificationRecipientGroup,
    NotificationRoute,
    NotificationTemplate,
)
from apps.notifications.services.delivery import (
    DeliveryReceipt,
    NotificationProviderRegistry,
    RetryableDeliveryError,
)
from apps.notifications.services.reliable_delivery import (
    claim_delivery,
    finish_delivery,
    recover_expired_deliveries,
)
from apps.notifications.tasks import dispatch_pending, route_recent_occurrences
from apps.organizations.models import OrganizationMembership, Role
from apps.tenancy.models import TenantMembership
from apps.users.models import User
from apps.workspace.services import save_workspace
from django.contrib.auth.models import Permission
from django.urls import reverse
from rest_framework.test import APIClient

from .test_worker_tenant_scope import resources as resources


@pytest.mark.postgres
@pytest.mark.django_db
def test_notifications_route_retry_recover_and_revalidate_recipient(
    resources, settings, monkeypatch
):
    settings.NOTIFICATION_API_ENABLED = True
    settings.ALERT_API_ENABLED = True
    settings.WORKSPACE_API_ENABLED = True
    settings.NOTIFICATION_ROUTING_ENABLED = True
    settings.NOTIFICATION_DELIVERY_ENABLED = True
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    (tenant, _), (endpoint, foreign) = resources
    device, org = endpoint.device, endpoint.device.organization
    admin = User.objects.create_superuser(email="sender-admin@example.test")
    recipient = User.objects.create_user(email="receiver@example.test")
    TenantMembership.objects.create(tenant=tenant, user=recipient, status="ACTIVE")
    role = Role.objects.create(organization=org, code="NOTIFY", name="Alerts recipient")
    permission = Permission.objects.get(codename="view_alertinstance")
    role.permissions.add(permission)
    OrganizationMembership.objects.create(
        user=recipient, organization=org, role=role, site=device.site
    )
    features = {"alerts.monitoring", "notifications.delivery"}
    modules = ["alerts", "notifications"]
    publish_catalog(
        {
            "modules": [{"code": code, "label": code} for code in modules],
            "features": [
                {"code": code, "label": code, "module": code.split(".")[0]}
                for code in sorted(features)
            ],
        },
        actor=admin,
    )
    configure_tenant(tenant.public_id, actor=admin, modules=modules, features=sorted(features))
    valid = VerifiedLicense(
        license_id=uuid4(),
        tenant_id=tenant.public_id,
        sequence=1,
        issued_at=0,
        not_before=0,
        expires_at=3600,
        modules=frozenset(modules),
        features=frozenset(features),
        device_capacity=2,
        collector_capacity=0,
    )
    monkeypatch.setattr(
        "apps.licensing.entitlements.evaluate_license", lambda _: LicenseEvaluation("VALID", valid)
    )
    now = datetime(2025, 1, 1, tzinfo=UTC)
    monkeypatch.setattr("apps.notifications.tasks.timezone.now", lambda: now)
    NotificationPreference.objects.create(organization=org, user=recipient, email_enabled=True)
    group = NotificationRecipientGroup.objects.create(organization=org, name="On-call group")
    group.members.add(recipient)
    template = NotificationTemplate.objects.create(
        organization=org,
        code="OPEN",
        event_type="TRIGGERED",
        subject_template="$severity: $title",
        body_template="$message",
    )
    for kind in ("WEB", "EMAIL", "SMS"):
        channel = NotificationChannel.objects.create(
            organization=org, name=kind, code=kind, channel_type=kind
        )
        selector = (
            {"recipient_group": group}
            if kind == "WEB"
            else {"recipient_role": role}
            if kind == "EMAIL"
            else {"recipient_user": recipient}
        )
        NotificationRoute.objects.create(
            channel=channel,
            event_type="TRIGGERED",
            minimum_severity="INFO",
            site=device.site,
            template=template,
            **selector,
        )
    rule = AlertRule.objects.create(organization=org, code="OVER", name="Overload")
    alert = AlertInstance.objects.create(
        organization=org,
        rule=rule,
        site=device.site,
        device=device,
        dedup_key="overload",
        title="Overload",
        severity="WARNING",
        first_triggered_at=now,
        last_triggered_at=now,
        context={
            "evaluator": "numeric-threshold.v1",
            "ownership": {
                "observed_tenant_id": str(tenant.public_id),
                "observed_organization_id": str(org.public_id),
                "observed_site_id": str(device.site.public_id),
                "observed_location_id": None,
            },
        },
    )
    AlertOccurrence.objects.create(alert=alert, occurrence_type="TRIGGERED", occurred_at=now)
    assert route_recent_occurrences() == 2
    assert route_recent_occurrences() == 0
    assert NotificationDelivery.objects.count() == 2

    class Mail:
        supports_idempotency = True
        keys = []

        @classmethod
        def send(cls, delivery):
            cls.keys.append(delivery.idempotency_key)
            assert delivery.recipient == recipient.email
            if len(cls.keys) == 1:
                raise RetryableDeliveryError("provider details should not persist")
            return DeliveryReceipt(accepted=True, provider_reference="fixture-receipt")

    monkeypatch.setitem(NotificationProviderRegistry._providers, "EMAIL", Mail)
    assert dispatch_pending() == 1
    email = NotificationDelivery.objects.get(channel__channel_type="EMAIL")
    assert email.status == "PENDING" and email.scheduled_for > now
    assert email.attempts.get().outcome == "TRANSIENT_PROVIDER"
    now = email.scheduled_for
    abandoned = claim_delivery(email.pk, now=now)
    assert abandoned is not None
    assert claim_delivery(email.pk, now=now) is None
    now = abandoned.claim_expires_at
    assert not finish_delivery(abandoned, "SENT", "PROVIDER_ACCEPTED", now=now, reference="stale")
    assert recover_expired_deliveries() == 1
    email.refresh_from_db()
    assert email.status == "PENDING"
    now = email.scheduled_for
    assert dispatch_pending() == 1
    email.refresh_from_db()
    assert email.provider_reference == "fixture-receipt"
    assert Mail.keys == [email.idempotency_key, email.idempotency_key]
    assert list(email.attempts.order_by("number").values_list("outcome", flat=True)) == [
        "TRANSIENT_PROVIDER",
        "CLAIM_EXPIRED",
        "PROVIDER_ACCEPTED",
    ]

    AlertOccurrence.objects.create(alert=alert, occurrence_type="TRIGGERED", occurred_at=now)
    assert route_recent_occurrences() == 2
    monkeypatch.delitem(NotificationProviderRegistry._providers, "EMAIL")
    assert dispatch_pending() == 1
    failed = NotificationDelivery.objects.get(channel__channel_type="EMAIL", status="FAILED")
    assert failed.attempts.get().outcome == "PROVIDER_UNCONFIRMED"
    assert failed.sent_at is None

    web = NotificationDelivery.objects.filter(channel__channel_type="WEB").first()
    client = APIClient()
    client.force_authenticate(recipient)
    headers = {
        "HTTP_X_TENANT_ID": str(tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(org.public_id),
    }
    url = reverse("notification-inbox")
    widget = reverse("operations-widget", args=["operations", "inbox"])
    dashboards = reverse("operations-dashboards")
    definition = {
        "navigation": [],
        "dashboards": [],
        "operations_dashboards": [
            {
                "code": "operations",
                "label": "Operations",
                "widgets": [
                    {
                        "code": "inbox",
                        "label": "Unread notifications",
                        "kind": "unread_notifications",
                        "sources": [str(alert.public_id)],
                        "x": 0,
                        "y": 0,
                        "width": 4,
                        "height": 2,
                    }
                ],
            }
        ],
    }
    extra_widgets = [
        {
            "code": kind,
            "label": kind,
            "kind": kind,
            "filters": {"severity": "WARNING", "lookback_hours": 24},
            "x": 4,
            "y": index * 2,
            "width": 4,
            "height": 2,
        }
        for index, kind in enumerate(
            (
                "active_alerts",
                "unacknowledged_alerts",
                "unread_notifications",
                "critical_alerts",
                "alert_severity",
            )
        )
    ]
    for item in extra_widgets:
        if item["kind"] != "unread_notifications":
            del item["filters"]["severity"]
    definition["operations_dashboards"][0]["widgets"].extend(extra_widgets)
    save_workspace(org.public_id, definition, actor=admin)
    assert client.get(widget, **headers).status_code == 404
    save_workspace(org.public_id, definition, actor=admin, publish=True)
    assert "sources" not in client.get(dashboards, **headers).json()["dashboards"][0]["widgets"][0]
    assert client.get(widget, **headers).json()["counts"] == {"unread": 2}

    def counts(kind):
        return client.get(
            reverse("operations-widget", args=["operations", kind]), **headers
        ).json()["counts"]

    assert counts("active_alerts") == {"active": 1}
    assert counts("unread_notifications") == {"unread": 2}
    assert counts("unacknowledged_alerts") == {"unacknowledged": 1}
    foreign_rule = AlertRule.objects.create(
        organization=foreign.device.organization, code="FOREIGN", name="Foreign"
    )
    AlertInstance.objects.create(
        organization=foreign.device.organization,
        rule=foreign_rule,
        site=foreign.device.site,
        device=foreign.device,
        dedup_key="foreign-incident",
        title="Foreign incident",
        severity="WARNING",
        first_triggered_at=now,
        last_triggered_at=now,
        context=alert.context,
    )
    assert counts("active_alerts") == {"active": 1}
    new_alert = AlertInstance.objects.create(
        organization=org,
        rule=rule,
        site=device.site,
        device=device,
        dedup_key="new-incident",
        title="New incident",
        severity="WARNING",
        first_triggered_at=now,
        last_triggered_at=now,
        context=alert.context,
    )
    assert counts("active_alerts") == {"active": 2}
    new_alert.status = "ACKNOWLEDGED"
    new_alert.acknowledged_at = now
    new_alert.save(update_fields=["status", "acknowledged_at"])
    assert counts("unacknowledged_alerts") == {"unacknowledged": 1}
    new_alert.status = "RESOLVED"
    new_alert.save(update_fields=["status"])
    assert counts("active_alerts") == {"active": 1}
    read = reverse("notification-inbox-read", args=[web.public_id])
    inbox = client.get(url, **headers).json()["results"]
    assert len(inbox) == 2
    assert inbox[0]["subject"] == "WARNING: Overload"
    stamp = client.post(read, **headers).json()["read_at"]
    assert stamp
    assert client.post(read, **headers).json()["read_at"] == stamp
    assert client.get(widget, **headers).json()["counts"] == {"unread": 1}
    assert counts("unread_notifications") == {"unread": 1}
    AlertInstance.objects.bulk_create(
        [
            AlertInstance(
                organization=org,
                rule=rule,
                site=device.site,
                device=device,
                dedup_key=f"bulk-{index}",
                title="Bulk alert",
                severity="CRITICAL" if index < 60 else "WARNING",
                first_triggered_at=now,
                last_triggered_at=now,
                context=alert.context,
            )
            for index in range(120)
        ]
        + [
            AlertInstance(
                organization=org,
                rule=rule,
                site=device.site,
                device=device,
                dedup_key="moved-alert",
                title="Moved alert",
                severity="CRITICAL",
                first_triggered_at=now,
                last_triggered_at=now,
                context={**alert.context, "ownership": {}},
            )
        ]
    )
    assert counts("active_alerts") == {"active": 121}
    assert counts("unacknowledged_alerts") == {"unacknowledged": 121}
    assert counts("critical_alerts") == {"critical": 60}
    assert counts("alert_severity") == {"WARNING": 61, "CRITICAL": 60}
    NotificationDelivery.objects.bulk_create(
        [
            NotificationDelivery(
                alert=alert,
                channel=web.channel,
                recipient_user=recipient,
                status="SENT",
                event_type="TRIGGERED",
                idempotency_key=f"bulk-{index}",
                scheduled_for=now,
                sent_at=now,
            )
            for index in range(102)
        ]
    )
    inbox_summary = reverse("operations-widget", args=["operations", "unread_notifications"])
    assert client.get(inbox_summary, **headers).json()["complete"] is False
    assert counts("unread_notifications") == {"unread": 100}
    AlertOccurrence.objects.create(alert=alert, occurrence_type="TRIGGERED", occurred_at=now)
    assert route_recent_occurrences() == 2
    role.permissions.remove(permission)
    assert dispatch_pending() == 0
    assert NotificationDelivery.objects.filter(status="SUPPRESSED").count() == 2
    assert client.get(url, **headers).json()["results"] == []
    assert client.post(read, **headers).status_code == 404
    assert client.get(widget, **headers).status_code == 404
    assert client.get(dashboards, **headers).json()["dashboards"] == []

    role.permissions.add(permission)
    NotificationRoute.objects.update(is_active=False)
    delayed_route = NotificationRoute.objects.create(
        channel=web.channel,
        event_type="TRIGGERED",
        minimum_severity="WARNING",
        recipient_user=recipient,
        delay_seconds=300,
        suppress_if_acknowledged=True,
    )
    AlertOccurrence.objects.create(alert=alert, occurrence_type="TRIGGERED", occurred_at=now)
    assert route_recent_occurrences() == 1
    delayed = NotificationDelivery.objects.get(route=delayed_route)
    assert delayed.scheduled_for == now + timedelta(minutes=5)
    assert dispatch_pending() == 0
    assert NotificationDelivery.objects.get(pk=delayed.pk).status == "PENDING"
    AlertInstance.objects.filter(pk=alert.pk).update(status="ACKNOWLEDGED", acknowledged_at=now)
    now = delayed.scheduled_for
    assert dispatch_pending() == 0
    assert NotificationDelivery.objects.get(pk=delayed.pk).status == "SUPPRESSED"
    repeat_route = NotificationRoute.objects.create(
        channel=web.channel,
        event_type="REPEATED",
        minimum_severity="WARNING",
        recipient_user=recipient,
    )
    AlertOccurrence.objects.create(
        alert=alert,
        occurrence_type="REPEATED",
        occurred_at=now,
        details={"notification_eligible": False},
    )
    assert route_recent_occurrences() == 0
    assert not NotificationDelivery.objects.filter(route=repeat_route).exists()
    AlertOccurrence.objects.create(
        alert=alert,
        occurrence_type="REPEATED",
        occurred_at=now,
        details={"notification_eligible": True},
    )
    assert route_recent_occurrences() == 1
    assert NotificationDelivery.objects.filter(route=repeat_route).count() == 1
