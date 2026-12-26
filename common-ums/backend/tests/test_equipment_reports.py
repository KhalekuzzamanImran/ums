import io
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from apps.alerts.models import AlertInstance, AlertRule
from apps.maintenance.models import MaintenancePlan
from apps.notifications.models import NotificationChannel, NotificationDelivery
from apps.reports.models import ReportDefinition, ReportParameter
from apps.reports.services.access import open_artifact, report_run_status
from apps.reports.services.interactive import request_report
from apps.reports.tasks import generate_report
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied
from django.utils import timezone
from openpyxl import load_workbook

from .test_worker_tenant_scope import resources as resources
from .test_workspace_templates import _customer

START = datetime(2025, 1, 1, tzinfo=UTC)


def _definition(org, code, handler, parameters, formats=("CSV", "XLSX", "PDF")):
    definition = ReportDefinition.objects.create(
        organization=org, code=code, name=code, handler_key=handler, allowed_formats=list(formats)
    )
    for key, kind, required in parameters:
        ReportParameter.objects.create(
            definition=definition, key=key, data_type=kind, is_required=required
        )
    return definition


def _run(customer, definition, parameters, output_format="CSV"):
    run = request_report(
        user=customer["reader"],
        organization=customer["org"],
        definition_id=definition.public_id,
        output_format=output_format,
        parameters=parameters,
    )
    assert generate_report(run.pk, str(customer["tenant"].public_id)) == str(run.public_id)
    run.refresh_from_db()
    assert run.status == "SUCCEEDED", (run.status, run.error_code)
    artifact = report_run_status(customer["reader"], customer["org"], run.public_id)["artifact_id"]
    stream, _, _ = open_artifact(customer["reader"], customer["org"], artifact)
    with stream:
        return stream.read(), artifact


@pytest.mark.postgres
@pytest.mark.django_db
def test_equipment_notification_and_plan_reports(resources, settings, monkeypatch, tmp_path):
    settings.OBJECT_STORAGE_BACKEND = "local"
    settings.REPORT_STORAGE_ROOT = tmp_path
    customer = _customer(resources, settings, monkeypatch)
    org, role = customer["org"], customer["role"]
    for codename in (
        "add_reportrun",
        "view_reportartifact",
        "view_notificationdelivery",
        "view_maintenanceplan",
    ):
        role.permissions.add(Permission.objects.get(codename=codename))
    asset = str(customer["assets"]["ELECTRICITY"].public_id)
    period = [("asset", "STRING", True), ("start", "DATETIME", True), ("end", "DATETIME", True)]
    two_hours = {"start": START.isoformat(), "end": (START + timedelta(hours=2)).isoformat()}

    runtime = _definition(
        org,
        "RUNTIME",
        "equipment.runtime_period.v1",
        [*period, ("role", "STRING", True), ("bucket_hours", "INTEGER", False)],
    )
    content, artifact = _run(
        customer, runtime, {"asset": asset, "role": "state", **two_hours, "bucket_hours": 1}
    )
    lines = content.decode().splitlines()
    assert lines[0] == "Start,End,Runtime seconds,Availability percent,Completeness"
    assert lines[1].endswith(",3600,100,COMPLETE") and lines[2].endswith(",0,0,COMPLETE")
    workbook, _ = _run(
        customer, runtime, {"asset": asset, "role": "state", **two_hours}, output_format="XLSX"
    )
    sheet = load_workbook(io.BytesIO(workbook)).active
    assert [cell.value for cell in sheet[2]][2:] == ["3600", "50", "COMPLETE"]
    pdf, _ = _run(customer, runtime, {"asset": asset, "role": "state", **two_hours}, "PDF")
    assert pdf.startswith(b"%PDF")

    ratio = _definition(
        org,
        "RATIO",
        "equipment.ratio_period.v1",
        [
            *period,
            ("metric", "STRING", True),
            ("consumption_role", "STRING", True),
            ("production_role", "STRING", True),
            ("bucket_hours", "INTEGER", False),
        ],
    )
    roles = {"consumption_role": "energy", "production_role": "output"}
    one_hour = {"start": START.isoformat(), "end": (START + timedelta(hours=1)).isoformat()}
    content, _ = _run(customer, ratio, {"asset": asset, "metric": "intensity", **roles, **one_hour})
    row = content.decode().splitlines()[1].split(",")
    assert row[2:5] == ["8", "kWh/kg", "COMPLETE"]
    assert [Decimal(value) for value in row[5:7]] == [96, 12]
    content, _ = _run(
        customer,
        ratio,
        {"asset": asset, "metric": "intensity", **roles, **two_hours, "bucket_hours": 1},
    )
    trend = [line.split(",") for line in content.decode().splitlines()[1:]]
    # The empty hour is reported as unavailable rather than zero.
    assert trend[0][2:5] == ["8", "kWh/kg", "COMPLETE"]
    assert trend[1][2:5] == ["", "kWh/kg", "INCOMPLETE_INPUT"]
    with pytest.raises(ValueError, match="Wh, kWh, or MWh"):
        _run(customer, ratio, {"asset": asset, "metric": "energy_efficiency", **roles, **one_hour})

    plans = _definition(org, "PLANS", "maintenance.plan_schedule.v1", [period[0]])
    MaintenancePlan.objects.create(
        asset=customer["assets"]["ELECTRICITY"],
        code="ANNUAL",
        title="Annual inspection",
        interval_days=30,
        anchor=START,
        next_due_at=START + timedelta(days=30),
    )
    content, _ = _run(customer, plans, {"asset": asset})
    assert "ANNUAL,Annual inspection,TIME,30," in content.decode()

    primary = customer["devices"]["ELECTRICITY"]
    now = timezone.now()
    alert = AlertInstance.objects.create(
        organization=org,
        rule=AlertRule.objects.create(organization=org, code="HIGH", name="High"),
        site=primary.site,
        device=primary,
        dedup_key="high",
        title="High",
        severity="WARNING",
        first_triggered_at=now,
        last_triggered_at=now,
    )
    channel = NotificationChannel.objects.create(
        organization=org, name="Web", code="WEB", channel_type="WEB"
    )
    for index, status in enumerate(("SENT", "FAILED")):
        NotificationDelivery.objects.create(
            alert=alert,
            channel=channel,
            event_type="TRIGGERED",
            status=status,
            idempotency_key=f"delivery-{index}",
            recipient="private-recipient@example.test",
            body="Confidential body",
            scheduled_for=now - timedelta(minutes=index),
        )
    deliveries = _definition(
        org, "DELIVERIES", "notifications.delivery_history.v1", period[1:], formats=("CSV",)
    )
    window = {
        "start": (now - timedelta(hours=1)).isoformat(),
        "end": (now + timedelta(hours=1)).isoformat(),
    }
    content, delivery_artifact = _run(customer, deliveries, window)
    text = content.decode()
    assert text.count(str(alert.public_id)) == 2 and ",SENT," in text and ",FAILED," in text
    assert "private-recipient" not in text and "Confidential" not in text

    # Revoking a source grant prevents new requests and downloads of earlier artifacts.
    role.permissions.remove(Permission.objects.get(codename="view_equipmentasset"))
    with pytest.raises(PermissionDenied):
        request_report(
            user=customer["reader"],
            organization=org,
            definition_id=runtime.public_id,
            output_format="CSV",
            parameters={"asset": asset, "role": "state", **two_hours},
        )
    with pytest.raises(PermissionDenied):
        open_artifact(customer["reader"], org, artifact)
    role.permissions.remove(Permission.objects.get(codename="view_notificationdelivery"))
    empty, _ = _run(customer, deliveries, window)
    assert str(alert.public_id) not in empty.decode()
    settings.MAINTENANCE_API_ENABLED = False
    with pytest.raises(PermissionDenied):
        _run(customer, plans, {"asset": asset})
