import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from apps.alerts.models import AlertInstance, AlertRule
from apps.alerts.services.derived_evaluation import (
    _continuous,
    _validate_rule,
    evaluate_derived_alert,
)
from apps.alerts.tasks import dispatch_derived_indicator_alerts
from apps.business.models import CalculationRun, DerivedMetricFormula, DerivedMetricValue
from apps.business.services.formula_units import validate_formula_units
from apps.business.services.formulas import FormulaEvaluationError
from apps.business.services.indicators import FEATURE, _calculate, configure_indicator
from apps.business.tasks import calculate_indicator, closed_interval
from apps.capabilities.services import configure_tenant, publish_catalog
from apps.catalog.models import Unit
from apps.licensing.entitlements import LicenseEvaluation
from apps.licensing.verification import VerifiedLicense
from apps.metrics.models import DeviceModelMetric, Metric
from apps.organizations.models import Organization, OrganizationMembership, Role
from apps.reports.models import ReportDefinition, ReportParameter
from apps.reports.services.access import open_artifact, report_run_status
from apps.reports.services.interactive import request_report
from apps.reports.tasks import generate_report
from apps.telemetry.models import NumericTelemetry
from apps.tenancy.models import TenantMembership
from apps.users.models import User
from apps.workspace.services import save_workspace
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.urls import reverse
from rest_framework.test import APIClient

from .test_worker_tenant_scope import resources as resources


def test_indicator_dimensions_and_complexity():
    validate_formula_units("energy / mass", {"energy": "kwh", "mass": "kg"}, "kwh/kg")
    for expression, unit in (
        ("energy + mass", "kwh"),
        ("energy / mass", "kg/kwh"),
        ("energy / mass ** 9", "kwh/kg"),
        ("f(energy, mass)", "kwh/kg"),
        ("energy" + " + energy" * 50, "kwh"),
    ):
        with pytest.raises(FormulaEvaluationError):
            validate_formula_units(expression, {"energy": "kwh", "mass": "kg"}, unit)


def test_schedule_uses_completed_utc_window():
    start, end = closed_interval(datetime(2025, 1, 1, 12, 21, tzinfo=UTC), 3600)
    assert start.hour == 11 and end.hour == 12 and end.minute == 0
    with pytest.raises(ValueError):
        closed_interval(end, 1)


@pytest.mark.postgres
@pytest.mark.django_db
def test_indicator_publication_execution_history_and_worker_scope(
    resources, settings, monkeypatch, tmp_path
):
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    settings.ALERT_MONITORING_ENABLED = True
    settings.ALERT_API_ENABLED = True
    settings.UTILITY_ANALYTICS_API_ENABLED = True
    settings.WORKSPACE_API_ENABLED = True
    settings.OBJECT_STORAGE_BACKEND = "local"
    settings.REPORT_STORAGE_ROOT = tmp_path
    (tenant, foreign), (endpoint, foreign_endpoint) = resources
    device = endpoint.device
    org = device.organization
    admin = User.objects.create_superuser(email="indicator-admin@example.test")
    reader = User.objects.create_user(email="indicator-reader@example.test")
    TenantMembership.objects.create(tenant=tenant, user=reader, status="ACTIVE")
    role = Role.objects.create(organization=org, code="INDICATORS", name="Indicators")
    role.permissions.add(
        Permission.objects.get(codename="view_numerictelemetry"),
        Permission.objects.get(codename="view_derivedmetric"),
    )
    write = Permission.objects.get(codename="add_derivedmetricvalue")
    OrganizationMembership.objects.create(
        user=reader, organization=org, role=role, site=device.site
    )
    features = [FEATURE, "utility.consumption", "utility.production", "alerts.monitoring"]
    publish_catalog(
        {
            "modules": [
                {"code": "utility", "label": "Utility"},
                {"code": "business", "label": "Business"},
                {"code": "alerts", "label": "Alerts"},
            ],
            "features": [
                {"code": code, "label": code, "module": code.split(".")[0]} for code in features
            ],
        },
        actor=admin,
    )
    configure_tenant(
        tenant.public_id,
        actor=admin,
        modules=["utility", "business", "alerts"],
        features=features,
    )
    active = VerifiedLicense(
        license_id=uuid4(),
        tenant_id=tenant.public_id,
        sequence=1,
        issued_at=0,
        not_before=0,
        expires_at=3600,
        modules=frozenset({"utility", "business", "alerts"}),
        features=frozenset(features),
        device_capacity=2,
        collector_capacity=0,
    )
    monkeypatch.setattr(
        "apps.capabilities.effective.evaluate_license", lambda _: LicenseEvaluation("VALID", active)
    )
    begin = datetime(2025, 1, 1, tzinfo=UTC)
    end = begin + timedelta(hours=1)
    bindings = {}
    for row, name, unit, quantity, operation in (
        (1, "energy", "kwh", 96, "consumption"),
        (2, "production", "kg", 12, "production"),
    ):
        measurement = DeviceModelMetric.objects.create(
            device_model=device.device_model,
            metric=Metric.objects.create(
                code=name,
                name=name,
                value_type="NUMERIC",
                semantic="INCREMENTAL",
                canonical_unit=Unit.objects.create(code=unit, name=unit, symbol=unit),
            ),
            metadata={"utility_role": operation, "incremental": {"interval_seconds": 3600}},
        )
        bindings[name] = {"device": str(device.public_id), "metric": str(measurement.public_id)}
        NumericTelemetry.objects.create(
            id=row,
            device=device,
            device_model_metric=measurement,
            observed_at=end,
            observed_tenant_id=tenant.public_id,
            observed_organization_id=org.public_id,
            observed_site_id=device.site.public_id,
            value=quantity,
            quality="GOOD",
            source_protocol="SNMP",
            event_key=name,
            ingestion_batch_id=1,
        )
    Unit.objects.create(code="kwh/kg", name="Energy intensity", symbol="kWh/kg")
    manifest = {
        "code": "intensity",
        "name": "Energy intensity",
        "unit": "kwh/kg",
        "expression": "energy / production",
        "valid_from": begin.isoformat(),
        "inputs": bindings,
    }
    kwargs = {"actor": admin, "organization_id": org.public_id}
    assert configure_indicator(manifest, **kwargs)["inputs"] == 2
    assert not DerivedMetricFormula.objects.exists()
    foreign_bindings = {
        **bindings,
        "energy": {**bindings["energy"], "device": str(foreign_endpoint.device.public_id)},
    }
    with pytest.raises(foreign_endpoint.device.__class__.DoesNotExist):
        configure_indicator({**manifest, "inputs": foreign_bindings}, **kwargs, publish=True)
    published = configure_indicator(manifest, **kwargs, publish=True)
    assert configure_indicator(manifest, **kwargs, publish=True) == published
    url = reverse("indicator-results", args=[published["formula"]])
    headers = {
        "HTTP_X_TENANT_ID": str(tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(org.public_id),
    }
    api = APIClient()
    api.force_authenticate(reader)
    period = {"start": begin.isoformat(), "end": end.isoformat()}
    assert api.post(url, period, format="json", **headers).status_code == 404
    role.permissions.add(write)
    result = api.post(url, period, format="json", **headers)
    assert result.status_code == 200, result.json()
    assert Decimal(result.json()["value"]) == 8
    assert result.json()["inputs"]["energy"]["device"] == str(device.public_id)
    assert api.post(url, period, format="json", **headers).json()["id"] == result.json()["id"]
    assert api.get(url, period, **headers).json()["results"] == [result.json()]
    assert CalculationRun.objects.count() == 1
    calculated = DerivedMetricValue.objects.get(public_id=result.json()["id"])
    alert_manifest = {
        "code": "HIGH_INTENSITY",
        "name": "High intensity",
        "derived_metric": str(calculated.derived_metric.public_id),
        "site": str(device.site.public_id),
        "evaluation_actor": str(reader.public_id),
        "evaluation_interval_seconds": 30,
        "severity": "WARNING",
        "operator": "GT",
        "threshold": "7",
        "clear_operator": "LT",
        "clear_threshold": "5",
        "duration_seconds": 0,
        "clear_duration_seconds": 0,
        "max_age_seconds": 7200,
    }
    manifest_path = tmp_path / "derived-alert.json"
    manifest_path.write_text(json.dumps(alert_manifest), encoding="utf-8")
    command_args = (
        str(manifest_path),
        "--actor",
        str(admin.public_id),
        "--organization",
        str(org.public_id),
    )
    call_command("configure_derived_alert", *command_args, stdout=StringIO())
    call_command("configure_derived_alert", *command_args, "--publish", stdout=StringIO())
    alert_rule = AlertRule.objects.get(organization=org, code="HIGH_INTENSITY")
    with patch("django.db.transaction.on_commit") as enqueue:
        assert dispatch_derived_indicator_alerts() == 1
        assert enqueue.call_count == 1
    alert_rule.refresh_from_db()
    assert alert_rule.next_evaluation_at is not None
    now = end + timedelta(minutes=5)
    assert evaluate_derived_alert(tenant.public_id, alert_rule.public_id, now=now) == "OPENED"
    assert evaluate_derived_alert(tenant.public_id, alert_rule.public_id, now=now) == "UNCHANGED"
    assert AlertInstance.objects.get(rule=alert_rule).context["last_result"] == str(
        calculated.public_id
    )
    incident = AlertInstance.objects.get(rule=alert_rule)
    incident_url = reverse("derived-incident", args=[incident.public_id])
    events_url = reverse("derived-incident-events", args=[incident.public_id])
    assert api.get(incident_url, **headers).status_code == 404
    role.permissions.add(Permission.objects.get(codename="view_alertinstance"))
    assert api.get(incident_url, **headers).json()["status"] == "OPEN"
    assert (
        api.post(incident_url, {"action": "acknowledge"}, format="json", **headers).status_code
        == 404
    )
    role.permissions.add(Permission.objects.get(codename="change_alertinstance"))
    assert (
        api.post(incident_url, {"action": "acknowledge"}, format="json", **headers).json()["status"]
        == "ACKNOWLEDGED"
    )
    assert {row["event"] for row in api.get(events_url, **headers).json()["results"]} == {
        "TRIGGERED",
        "ACKNOWLEDGED",
    }
    task_args = [
        str(tenant.public_id),
        str(org.public_id),
        published["formula"],
        str(reader.public_id),
        *period.values(),
    ]
    assert calculate_indicator(*task_args) == result.json()["id"]
    with pytest.raises(Organization.DoesNotExist):
        calculate_indicator(str(foreign.public_id), *task_args[1:])
    NumericTelemetry.objects.filter(id=2).update(observed_tenant_id=foreign.public_id)
    incomplete = api.post(url, period, format="json", **headers)
    assert (
        incomplete.json()["value"] is None and incomplete.json()["quality"] == "INSUFFICIENT_DATA"
    )
    assert DerivedMetricValue.objects.count() == 2
    dashboard = {
        "navigation": [],
        "dashboards": [],
        "indicator_dashboards": [
            {
                "code": "production",
                "label": "Production monitoring",
                "widgets": [
                    {
                        "code": "intensity",
                        "label": "Energy intensity",
                        "formula": published["formula"],
                        "x": 0,
                        "y": 0,
                        "width": 3,
                        "height": 4,
                    }
                ],
            }
        ],
    }
    dashboard_url = reverse("indicator-dashboards")
    widget_url = reverse("indicator-dashboard-widget", args=["production", "intensity"])
    save_workspace(org.public_id, dashboard, actor=admin)
    assert api.get(dashboard_url, period, **headers).json()["dashboards"] == []
    save_workspace(org.public_id, dashboard, actor=admin, publish=True)
    assert (
        api.get(dashboard_url, period, **headers).json()["dashboards"][0]["widgets"][0]["unit"]
        == "kwh/kg"
    )
    assert api.get(widget_url, period, **headers).json()["results"][1]["id"] == result.json()["id"]

    report_role = Role.objects.create(organization=org, code="REPORTER", name="Reports")
    report_role.permissions.add(
        Permission.objects.get(codename="add_reportrun"),
        Permission.objects.get(codename="view_reportartifact"),
    )
    OrganizationMembership.objects.create(user=reader, organization=org, role=report_role)
    report = ReportDefinition.objects.create(
        organization=org,
        code="energy",
        name="Energy",
        data_source="business",
        handler_key="business.period_indicator.v1",
        allowed_formats=["CSV", "XLSX", "PDF"],
    )
    ReportParameter.objects.create(
        definition=report, key="result", data_type="STRING", is_required=True
    )
    artifacts = []
    for fmt, magic in (("CSV", b"Name,"), ("XLSX", b"PK"), ("PDF", b"%PDF")):
        run = request_report(
            user=reader,
            organization=org,
            definition_id=report.public_id,
            output_format=fmt,
            parameters={"result": result.json()["id"]},
        )
        assert generate_report(run.pk, str(tenant.public_id)) == str(run.public_id)
        status = report_run_status(reader, org, run.public_id)
        assert status["run_state"] == "SUCCEEDED"
        artifacts.append(status["artifact_id"])
        stream, _, _ = open_artifact(reader, org, status["artifact_id"])
        with stream:
            assert stream.read().startswith(magic)
    assert (
        api.post(incident_url, {"action": "resolve"}, format="json", **headers).json()["status"]
        == "RESOLVED"
    )
    role.permissions.remove(Permission.objects.get(codename="view_numerictelemetry"))
    assert api.get(incident_url, **headers).status_code == 404
    assert api.get(events_url, **headers).status_code == 404
    with pytest.raises(PermissionDenied):
        evaluate_derived_alert(
            tenant.public_id, alert_rule.public_id, now=now + timedelta(seconds=1)
        )
    assert api.get(dashboard_url, period, **headers).json()["dashboards"] == []
    assert api.get(widget_url, period, **headers).status_code == 404
    with pytest.raises(PermissionDenied):
        open_artifact(reader, org, artifacts[0])
    with pytest.raises(PermissionDenied):
        report_run_status(reader, org, run.public_id)
    assert api.get(url, period, **headers).status_code == 404


def test_indicator_arithmetic_marks_unavailable_results():
    assert _calculate("value / count", {"value": "2", "count": "0"}) == (None, "CALCULATION_ERROR")
    assert _calculate("a * factor", {"a": None, "factor": "2"}) == (None, "INSUFFICIENT_DATA")


def test_derived_alert_conditions_require_bounded_hysteresis_and_contiguous_periods():
    rule = AlertRule(
        source_type="DERIVED_METRIC",
        derived_metric_id=1,
        evaluation_actor_id=1,
        operator="GT",
        threshold_value=Decimal("10"),
        clear_operator="LT",
        clear_threshold_value=Decimal("8"),
        max_age_seconds=300,
        duration_seconds=120,
        clear_duration_seconds=0,
    )
    _validate_rule(rule)
    start = datetime(2025, 1, 1, tzinfo=UTC)
    rows = [
        SimpleNamespace(
            period_start=start + timedelta(seconds=offset),
            period_end=start + timedelta(seconds=offset + 60),
            value=Decimal("11"),
            quality="GOOD",
        )
        for offset in (0, 60)
    ]
    assert _continuous(rows, comparison="GT", boundary=Decimal("10"), duration=120)
    rows[1].period_start += timedelta(seconds=1)
    assert not _continuous(rows, comparison="GT", boundary=Decimal("10"), duration=120)
    rule.max_age_seconds = 0
    with pytest.raises(ValueError):
        _validate_rule(rule)
