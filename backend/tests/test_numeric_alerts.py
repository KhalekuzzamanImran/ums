import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from io import StringIO
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import pytest
from apps.alerts.models import (
    AlertInstance,
    AlertOccurrence,
    AlertRule,
    MaintenanceWindow,
    MeasurementMonitor,
)
from apps.alerts.services.lifecycle import AlertLifecycleService
from apps.alerts.services.measurement_monitor import evaluate_measurement_monitor, monitor_condition
from apps.alerts.services.numeric_evaluation import _condition_continuous, _policy
from apps.alerts.tasks import evaluate_numeric_rule
from apps.capabilities.services import configure_tenant, publish_catalog
from apps.licensing.entitlements import LicenseEvaluation
from apps.licensing.verification import VerifiedLicense
from apps.metrics.models import DeviceModelMetric, Metric
from apps.organizations.models import OrganizationMembership, Role
from apps.telemetry.models import LatestNumericTelemetry, NumericTelemetry
from apps.tenancy.models import TenantMembership
from apps.users.models import User
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.db import connections
from django.urls import reverse
from rest_framework.test import APIClient

from .test_worker_tenant_scope import resources as resources


@pytest.mark.postgres
@pytest.mark.django_db
def test_threshold_duration_recovery_maintenance_and_operator_scope(
    resources, monkeypatch, settings, tmp_path
):
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    settings.ALERT_API_ENABLED = True
    (tenant, other), (endpoint, _) = resources
    device, org = endpoint.device, endpoint.device.organization
    admin = User.objects.create_superuser(email="alerts-admin@example.test")
    reader = User.objects.create_user(email="alerts-reader@example.test")
    TenantMembership.objects.create(tenant=tenant, user=reader, status="ACTIVE")
    access = Role.objects.create(organization=org, code="ALERTS", name="Read alerts")
    access.permissions.add(Permission.objects.get(codename="view_alertinstance"))
    OrganizationMembership.objects.create(
        user=reader, organization=org, site=device.site, role=access
    )
    publish_catalog(
        {
            "modules": [{"code": "alerts", "label": "Alerts"}],
            "features": [{"code": "alerts.monitoring", "label": "Monitor", "module": "alerts"}],
        },
        actor=admin,
    )
    configure_tenant(
        tenant.public_id, actor=admin, modules=["alerts"], features=["alerts.monitoring"]
    )
    license = VerifiedLicense(
        license_id=uuid4(),
        tenant_id=tenant.public_id,
        sequence=1,
        issued_at=0,
        not_before=0,
        expires_at=3600,
        modules=frozenset({"alerts"}),
        features=frozenset({"alerts.monitoring"}),
        device_capacity=1,
        collector_capacity=0,
    )
    monkeypatch.setattr(
        "apps.licensing.entitlements.evaluate_license",
        lambda _: LicenseEvaluation("VALID", license),
    )
    now = datetime(2025, 2, 1, 12, tzinfo=UTC)
    monkeypatch.setattr("apps.alerts.services.numeric_evaluation.timezone.now", lambda: now)
    metric = DeviceModelMetric.objects.create(
        device_model=device.device_model,
        metric=Metric.objects.create(
            code="pressure", name="Pressure", semantic="GAUGE", value_type="NUMERIC"
        ),
        metadata={"alert_max_age_seconds": 60, "alert_max_gap_seconds": 30},
    )
    document = tmp_path / "pressure.json"
    document.write_text(
        json.dumps(
            {
                "code": "HIGH_PRESSURE",
                "name": "High pressure",
                "device": str(device.public_id),
                "metric": str(metric.public_id),
                "severity": "WARNING",
                "operator": "GT",
                "threshold": "20",
                "clear_operator": "LT",
                "clear_threshold": "15",
                "duration_seconds": 30,
                "clear_duration_seconds": 0,
            }
        ),
        encoding="utf-8",
    )
    args = (str(document), "--actor", str(admin.public_id), "--organization", str(org.public_id))
    call_command("configure_numeric_alert", *args, stdout=StringIO())
    assert not AlertRule.objects.exists()
    call_command("configure_numeric_alert", *args, "--publish", stdout=StringIO())
    rule = AlertRule.objects.get()
    assert evaluate_numeric_rule(tenant.public_id, rule.public_id) == "UNAVAILABLE"
    with pytest.raises(AlertRule.DoesNotExist):
        evaluate_numeric_rule(other.public_id, rule.public_id)

    ownership = {
        "observed_tenant_id": tenant.public_id,
        "observed_organization_id": org.public_id,
        "observed_site_id": device.site.public_id,
    }
    latest = LatestNumericTelemetry.objects.create(
        device=device,
        device_model_metric=metric,
        observed_at=now,
        value=21,
        source_protocol="SNMP",
        quality="GOOD",
        **ownership,
    )
    assert evaluate_numeric_rule(tenant.public_id, rule.public_id) == "UNCHANGED"
    for row, point in enumerate((now - timedelta(seconds=30), now), 1):
        NumericTelemetry.objects.create(
            id=row,
            device=device,
            device_model_metric=metric,
            observed_at=point,
            value=21,
            source_protocol="SNMP",
            event_key=f"pressure-{row}",
            quality="GOOD",
            ingestion_batch_id=1,
            **ownership,
        )
    window = MaintenanceWindow.objects.create(
        organization=org,
        name="Service",
        starts_at=now - timedelta(minutes=1),
        ends_at=now + timedelta(minutes=1),
        suppress_alerts=True,
    )
    assert evaluate_numeric_rule(tenant.public_id, rule.public_id) == "SUPPRESSED"
    MaintenanceWindow.objects.filter(pk=window.pk).update(is_active=False)
    assert evaluate_numeric_rule(tenant.public_id, rule.public_id) == "OPENED"
    assert evaluate_numeric_rule(tenant.public_id, rule.public_id) == "UNCHANGED"
    alert = AlertInstance.objects.get()
    url = reverse("numeric-alert", args=[alert.public_id])
    api = APIClient()
    api.force_authenticate(reader)
    headers = {
        "HTTP_X_TENANT_ID": str(tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(org.public_id),
    }
    assert api.get(url, **headers).json()["status"] == "OPEN"
    action = {"action": "acknowledge"}
    assert api.post(url, action, format="json", **headers).status_code == 404
    access.permissions.add(Permission.objects.get(codename="change_alertinstance"))
    for _ in range(2):
        assert api.post(url, action, format="json", **headers).json()["status"] == "ACKNOWLEDGED"
    assert AlertOccurrence.objects.filter(occurrence_type="ACKNOWLEDGED").count() == 1
    now += timedelta(seconds=10)
    LatestNumericTelemetry.objects.filter(pk=latest.pk).update(observed_at=now, value=18)
    assert evaluate_numeric_rule(tenant.public_id, rule.public_id) == "UNCHANGED"
    now += timedelta(seconds=10)
    LatestNumericTelemetry.objects.filter(pk=latest.pk).update(observed_at=now, value=11)
    assert evaluate_numeric_rule(tenant.public_id, rule.public_id) == "RECOVERED"
    assert api.get(url, **headers).json()["status"] == "RESOLVED"
    assert api.post(url, action, format="json", **headers).status_code == 409

    monitor_path = tmp_path / "stale.json"
    monitor_path.write_text(
        json.dumps(
            {
                "code": "STALE_PRESSURE",
                "name": "Stale pressure",
                "device": str(device.public_id),
                "metric": str(metric.public_id),
                "condition": "STALE",
                "severity": "WARNING",
                "max_age_seconds": 10,
                "evaluation_interval": 5,
                "abnormal_state": "",
            }
        ),
        encoding="utf-8",
    )
    monitor_args = (
        str(monitor_path),
        "--actor",
        str(admin.public_id),
        "--organization",
        str(org.public_id),
    )
    call_command("configure_measurement_monitor", *monitor_args, "--publish", stdout=StringIO())
    monitor = MeasurementMonitor.objects.get()
    now += timedelta(seconds=11)
    assert evaluate_measurement_monitor(tenant.public_id, monitor.public_id) == "OPENED"
    assert evaluate_measurement_monitor(tenant.public_id, monitor.public_id) == "NOT_DUE"
    health = AlertInstance.objects.get(rule=monitor.rule)
    detail = reverse("operational-alert", args=[health.public_id])
    history = reverse("operational-alert-events", args=[health.public_id])
    assert api.get(reverse("numeric-alert", args=[health.public_id]), **headers).status_code == 404
    assert api.get(detail, **headers).json()["status"] == "OPEN"
    listing = reverse("operational-alert-list")
    visible = api.get(listing, {"device": str(device.public_id), "active_only": "true"}, **headers)
    assert [item["id"] for item in visible.json()["results"]] == [str(health.public_id)]
    now += timedelta(seconds=5)
    LatestNumericTelemetry.objects.filter(pk=latest.pk).update(observed_at=now)
    assert evaluate_measurement_monitor(tenant.public_id, monitor.public_id) == "RECOVERED"
    assert [item["event"] for item in api.get(history, **headers).json()["results"]] == [
        "RESOLVED",
        "TRIGGERED",
    ]
    now += timedelta(seconds=11)
    assert evaluate_measurement_monitor(tenant.public_id, monitor.public_id) == "OPENED"


def test_monitor_distinguishes_missing_stale_and_invalid_quality():
    now = datetime(2025, 1, 1, tzinfo=UTC)
    monitor = SimpleNamespace(
        condition="MISSING",
        max_age_seconds=60,
        created_at=now - timedelta(seconds=60),
        abnormal_state="TRIPPED",
    )
    assert monitor_condition(monitor, None, now) is True
    observation = SimpleNamespace(
        observed_at=now - timedelta(seconds=61), quality="BAD", value="TRIPPED"
    )
    monitor.condition = "STALE"
    assert monitor_condition(monitor, observation, now) is True
    monitor.condition = "STATE"
    assert monitor_condition(monitor, observation, now) is None
    observation.observed_at = now
    observation.quality = "GOOD"
    assert monitor_condition(monitor, observation, now) is True
    monitor.condition = "COMMUNICATION"
    observation.quality = "TIMEOUT"
    assert monitor_condition(monitor, observation, now) is True
    observation.quality = "BAD"
    assert monitor_condition(monitor, observation, now) is None


@pytest.mark.parametrize(
    ("trigger", "clear", "trigger_value", "clear_value"),
    [("EQ", "NE", 10, 11), ("NE", "EQ", 11, 10)],
)
def test_discrete_numeric_conditions_are_complementary(trigger, clear, trigger_value, clear_value):
    rule = AlertRule(
        operator=trigger,
        threshold_value=10,
        clear_operator=clear,
        clear_threshold_value=10,
        device_model_metric=DeviceModelMetric(
            metric=Metric(value_type="NUMERIC"), metadata={"alert_max_age_seconds": 60}
        ),
    )
    _, gap = _policy(rule)
    condition = {"device": None, "measurement": None, "scope": {}, "duration": 0, "gap": gap}
    assert _condition_continuous(
        SimpleNamespace(value=trigger_value),
        comparison=trigger,
        boundary=rule.threshold_value,
        **condition,
    )
    assert not _condition_continuous(
        SimpleNamespace(value=trigger_value),
        comparison=clear,
        boundary=rule.clear_threshold_value,
        **condition,
    )
    assert _condition_continuous(
        SimpleNamespace(value=clear_value),
        comparison=clear,
        boundary=rule.clear_threshold_value,
        **condition,
    )
    rule.clear_threshold_value = 11
    with pytest.raises(ValueError, match="complementary"):
        _policy(rule)
    rule.clear_threshold_value = 10
    rule.clear_operator = trigger
    with pytest.raises(ValueError, match="complementary"):
        _policy(rule)


@pytest.mark.postgres
@pytest.mark.django_db(transaction=True)
def test_concurrent_first_triggers_share_one_incident(resources, monkeypatch):
    _, (endpoint, _) = resources
    device = endpoint.device
    rule = AlertRule.objects.create(
        organization=device.organization,
        site=device.site,
        device=device,
        code="CONCURRENT_TRAP",
        name="Concurrent trap",
        source_type="SNMP_TRAP",
        repeat_notification_seconds=60,
    )
    now = datetime(2025, 2, 1, 12, tzinfo=UTC)
    monkeypatch.setattr("apps.alerts.services.lifecycle.timezone.now", lambda: now)
    ready = Barrier(2)

    def trigger(value):
        try:
            ready.wait(timeout=10)
            _, created = AlertLifecycleService.trigger(rule, device=device, numeric_value=value)
            return created
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(trigger, (1, 2))) == [False, True]

    incident = AlertInstance.objects.get(rule=rule, device=device)
    assert incident.occurrence_count == 2
    occurrences = incident.occurrences.order_by("pk").values_list("occurrence_type", flat=True)
    assert list(occurrences) == ["TRIGGERED", "REPEATED"]
    assert incident.occurrences.get(occurrence_type="REPEATED").details == {
        "notification_eligible": False
    }
    now += timedelta(seconds=60)
    AlertLifecycleService.trigger(rule, device=device)
    latest = incident.occurrences.latest("pk")
    assert latest.details == {"notification_eligible": True}
