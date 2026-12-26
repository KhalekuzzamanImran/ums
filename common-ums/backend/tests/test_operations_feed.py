"""Organization-wide alarm and work-order feeds (UI-07)."""

from datetime import timedelta

import pytest
from apps.alerts.models import AlertInstance, AlertRule
from apps.devices.models import Device
from apps.devices.protocol_setup import commissioning_scope
from apps.maintenance.models import WorkOrder
from apps.organizations.models import OrganizationMembership, Role, Site
from apps.tenancy.models import MembershipStatus, TenantMembership
from apps.users.models import User
from django.contrib.auth.models import Permission
from django.utils import timezone
from rest_framework.test import APIClient

from .test_worker_tenant_scope import resources as resources
from .test_workspace_templates import _customer

ALERTS = "/api/v1/alerts/feed/"
ORDERS = "/api/v1/maintenance/work-orders/feed/"


def _alert(org, rule, device, index, *, severity="WARNING", status="OPEN", ago=10):
    now = timezone.now()
    return AlertInstance.objects.create(
        organization=org,
        rule=rule,
        site=device.site,
        device=device,
        dedup_key=f"feed-{device.code}-{index}",
        title=f"Alert {device.code} {index}",
        severity=severity,
        status=status,
        first_triggered_at=now - timedelta(hours=2),
        last_triggered_at=now - timedelta(minutes=ago),
        context={
            "evaluator": "numeric-threshold.v1",
            "ownership": {
                "observed_tenant_id": str(org.tenant.public_id),
                "observed_organization_id": str(org.public_id),
                "observed_site_id": str(device.site.public_id),
                "observed_location_id": None,
            },
        },
    )


@pytest.fixture
def feed(resources, settings, monkeypatch):
    customer = _customer(resources, settings, monkeypatch)
    settings.OPERATIONS_FEED_API_ENABLED = True
    org, site = customer["org"], customer["site"]
    primary = customer["devices"]["ELECTRICITY"]
    second = Site.objects.create(
        organization=org, concern=site.concern, code="S2", name="Second site"
    )
    remote = Device.objects.create(
        organization=org,
        site=second,
        device_model=primary.device_model,
        code="REMOTE",
        name="Remote",
    )
    rule = AlertRule.objects.create(organization=org, code="FEED", name="Feed")
    local = [
        _alert(org, rule, primary, 0, severity="CRITICAL", ago=5),
        _alert(org, rule, primary, 1, status="RESOLVED", ago=20),
        _alert(org, rule, primary, 2, ago=60 * 24 * 10),  # outside the default 7-day lookback
    ]
    remote_alert = _alert(org, rule, remote, 0, ago=1)
    # A foreign evaluator and mismatched provenance are never listed.
    spoofed = _alert(org, rule, primary, 9, ago=2)
    AlertInstance.objects.filter(pk=spoofed.pk).update(
        context={
            **spoofed.context,
            "ownership": {
                **spoofed.context["ownership"],
                "observed_site_id": str(second.public_id),
            },
        }
    )
    asset = customer["assets"]["ELECTRICITY"]
    now = timezone.now()
    orders = [
        WorkOrder.objects.create(
            organization=org,
            asset=asset,
            scope=commissioning_scope(asset.device),
            title=title,
            due_at=now + delta,
        )
        for title, delta in (("Later", timedelta(days=3)), ("Overdue", -timedelta(days=1)))
    ]
    site_reader = User.objects.create_user(email="feed-site@example.test")
    TenantMembership.objects.create(
        tenant=customer["tenant"], user=site_reader, status=MembershipStatus.ACTIVE
    )
    OrganizationMembership.objects.create(
        user=site_reader, organization=org, role=customer["role"], site=second
    )
    return {
        **customer,
        "second": second,
        "local": local,
        "remote": remote_alert,
        "spoofed": spoofed,
        "orders": orders,
        "site_reader": site_reader,
    }


def _client(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def _headers(feed, **extra):
    return {
        "HTTP_X_TENANT_ID": str(feed["tenant"].public_id),
        "HTTP_X_ORGANIZATION_ID": str(feed["org"].public_id),
        **extra,
    }


@pytest.mark.django_db
def test_alert_feed_lists_authorized_alerts_newest_first_with_filters(feed):
    client = _client(feed["reader"])
    response = client.get(ALERTS, **_headers(feed))
    assert response.status_code == 200 and response["Cache-Control"] == "no-store"
    body = response.json()
    expected = [feed["remote"], feed["local"][0], feed["local"][1]]
    assert [row["id"] for row in body["results"]] == [str(alert.public_id) for alert in expected]
    assert body["total"] == 3 and body["truncated"] is False
    assert body["results"][1]["severity"] == "CRITICAL"

    active = client.get(ALERTS, {"active_only": "true"}, **_headers(feed)).json()
    assert {row["status"] for row in active["results"]} == {"OPEN"} and active["total"] == 2
    critical = client.get(ALERTS, {"severity": "CRITICAL"}, **_headers(feed)).json()
    assert [row["id"] for row in critical["results"]] == [str(feed["local"][0].public_id)]
    longer = client.get(ALERTS, {"lookback_hours": 744}, **_headers(feed)).json()
    assert longer["total"] == 4
    by_site = client.get(ALERTS, {"site": str(feed["second"].public_id)}, **_headers(feed)).json()
    assert [row["id"] for row in by_site["results"]] == [str(feed["remote"].public_id)]
    in_context = client.get(
        ALERTS, **_headers(feed, HTTP_X_SITE_ID=str(feed["site"].public_id))
    ).json()
    assert str(feed["remote"].public_id) not in {row["id"] for row in in_context["results"]}


@pytest.mark.django_db
def test_alert_feed_truncates_at_the_limit(feed, monkeypatch):
    monkeypatch.setattr("api.v1.operations_feed.FEED_LIMIT", 2)
    body = _client(feed["reader"]).get(ALERTS, **_headers(feed)).json()
    assert len(body["results"]) == 2 and body["total"] == 3 and body["truncated"] is True


@pytest.mark.django_db
def test_feeds_are_narrowed_to_granted_sites_and_revocable(feed):
    client = _client(feed["site_reader"])
    body = client.get(ALERTS, **_headers(feed)).json()
    assert [row["id"] for row in body["results"]] == [str(feed["remote"].public_id)]
    # Requesting a site outside the grant yields no rows from it.
    assert (
        client.get(ALERTS, {"site": str(feed["site"].public_id)}, **_headers(feed)).status_code
        == 403
    )
    feed["role"].permissions.remove(Permission.objects.get(codename="view_alertinstance"))
    assert client.get(ALERTS, **_headers(feed)).status_code == 403


@pytest.mark.django_db
def test_feeds_deny_other_tenants_non_members_and_anonymous(feed):
    outsider = User.objects.create_user(email="feed-outsider@example.test")
    assert _client(outsider).get(ALERTS, **_headers(feed)).status_code == 403
    other_org = feed["other"].organizations.get()
    foreign = {
        "HTTP_X_TENANT_ID": str(feed["other"].public_id),
        "HTTP_X_ORGANIZATION_ID": str(other_org.public_id),
    }
    assert _client(feed["reader"]).get(ALERTS, **foreign).status_code == 403
    # The organization header must belong to the selected tenant.
    mixed = _headers(feed, HTTP_X_ORGANIZATION_ID=str(other_org.public_id))
    assert _client(feed["reader"]).get(ALERTS, **mixed).status_code == 403
    assert APIClient().get(ALERTS, **_headers(feed)).status_code == 401
    # A superuser without tenant membership gets no implicit access.
    assert _client(feed["admin"]).get(ALERTS, **_headers(feed)).status_code == 403


@pytest.mark.django_db
def test_feed_rejects_invalid_filters(feed):
    client = _client(feed["reader"])
    for params in (
        {"severity": "LOUD"},
        {"lookback_hours": 0},
        {"lookback_hours": 745},
        {"site": "not-a-uuid"},
        {"site": str(feed["other"].organizations.get().sites.get().public_id)},
    ):
        assert client.get(ALERTS, params, **_headers(feed)).status_code == 400, params
    assert client.get(ORDERS, {"due": "never"}, **_headers(feed)).status_code == 400


@pytest.mark.django_db
def test_work_order_feed_lists_authorized_orders_by_due_date(feed):
    client = _client(feed["reader"])
    body = client.get(ORDERS, **_headers(feed)).json()
    assert [row["title"] for row in body["results"]] == ["Overdue", "Later"]
    assert body["total"] == 2 and body["truncated"] is False
    overdue = client.get(ORDERS, {"due": "overdue"}, **_headers(feed)).json()
    assert [row["title"] for row in overdue["results"]] == ["Overdue"]
    # The site reader holds no grant on the primary site's asset.
    assert _client(feed["site_reader"]).get(ORDERS, **_headers(feed)).json()["total"] == 0
    feed["role"].permissions.remove(Permission.objects.get(codename="view_workorder"))
    assert client.get(ORDERS, **_headers(feed)).status_code == 403


@pytest.mark.django_db
def test_feeds_are_hidden_while_switches_are_off(feed, settings):
    client = _client(feed["reader"])
    settings.ALERT_API_ENABLED = False
    assert client.get(ALERTS, **_headers(feed)).status_code == 404
    assert client.get(ORDERS, **_headers(feed)).status_code == 200
    settings.OPERATIONS_FEED_API_ENABLED = False
    assert client.get(ORDERS, **_headers(feed)).status_code == 404
    assert Role.objects.filter(code="TEMPLATES").exists()
