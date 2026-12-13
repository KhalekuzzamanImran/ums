import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from io import StringIO
from threading import Barrier
from uuid import uuid4

import pytest
from apps.alerts.services.numeric_evaluation import _suppressed
from apps.capabilities.services import configure_tenant, publish_catalog
from apps.catalog.models import Unit, Utility
from apps.configuration.models import (
    EquipmentAsset,
    EquipmentMeasurementBinding,
    EquipmentTemplate,
    UtilitySystem,
)
from apps.licensing.entitlements import LicenseEvaluation
from apps.licensing.verification import VerifiedLicense
from apps.maintenance.models import MaintenancePlan, WorkOrder
from apps.maintenance.services.orders import change_work_order, schedule_due_plan
from apps.maintenance.tasks import dispatch_due_maintenance
from apps.metrics.models import DeviceModelMetric, Metric
from apps.organizations.models import OrganizationMembership, Role
from apps.reports.models import ReportDefinition, ReportParameter
from apps.reports.services.access import open_artifact, report_run_status
from apps.reports.services.interactive import request_report
from apps.reports.tasks import generate_report
from apps.telemetry.models import LatestNumericTelemetry, NumericTelemetry
from apps.tenancy.models import TenantMembership
from apps.users.models import User
from apps.workspace.services import save_workspace
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.db import connection, connections
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

from .test_worker_tenant_scope import resources as resources


@pytest.mark.postgres
@pytest.mark.django_db(transaction=True)
def test_recurring_and_corrective_orders_enforce_scope_and_checklists(
    resources, monkeypatch, settings, tmp_path
):
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    settings.MAINTENANCE_API_ENABLED = True
    settings.WORKSPACE_API_ENABLED = True
    settings.MAINTENANCE_SCHEDULING_ENABLED = True
    settings.OBJECT_STORAGE_BACKEND = "local"
    settings.REPORT_STORAGE_ROOT = tmp_path
    (tenant, other), (endpoint, _) = resources
    device, org = endpoint.device, endpoint.device.organization
    admin = User.objects.create_superuser(email="maintenance-admin@example.test")
    technician = User.objects.create_user(email="technician@example.test")
    outsider = User.objects.create_user(email="outsider@example.test")
    TenantMembership.objects.create(tenant=tenant, user=technician, status="ACTIVE")
    TenantMembership.objects.create(tenant=other, user=outsider, status="ACTIVE")
    role = Role.objects.create(organization=org, code="WORK", name="Technicians")
    for permission in ("view_workorder", "add_workorder", "change_workorder"):
        role.permissions.add(Permission.objects.get(codename=permission))
    OrganizationMembership.objects.create(
        user=technician, organization=org, role=role, site=device.site
    )
    reporter = Role.objects.create(organization=org, code="EXPORT", name="Report exports")
    for permission in ("add_reportrun", "view_reportartifact"):
        reporter.permissions.add(Permission.objects.get(codename=permission))
    OrganizationMembership.objects.create(user=technician, organization=org, role=reporter)
    feature = "maintenance.work_orders"
    publish_catalog(
        {
            "modules": [{"code": "maintenance", "label": "Maintenance"}],
            "features": [{"code": feature, "label": "Work orders", "module": "maintenance"}],
        },
        actor=admin,
    )
    configure_tenant(tenant.public_id, actor=admin, modules=["maintenance"], features=[feature])
    license = VerifiedLicense(
        license_id=uuid4(),
        tenant_id=tenant.public_id,
        sequence=1,
        issued_at=0,
        not_before=0,
        expires_at=3600,
        modules=frozenset({"maintenance"}),
        features=frozenset({feature}),
        device_capacity=2,
        collector_capacity=0,
    )
    monkeypatch.setattr(
        "apps.licensing.entitlements.evaluate_license",
        lambda _: LicenseEvaluation("VALID", license),
    )
    asset = EquipmentAsset.objects.create(
        device=device,
        system=UtilitySystem.objects.create(
            site=device.site,
            utility=Utility.objects.create(code="STEAM", name="Steam"),
            code="steam",
            name="Steam",
        ),
        template=EquipmentTemplate.objects.create(
            code="BOILER",
            name="Boiler",
            kind="STEAM_BOILER",
            device_model=device.device_model,
        ),
    )
    now = datetime(2025, 2, 1, tzinfo=UTC)
    monkeypatch.setattr("apps.maintenance.tasks.timezone.now", lambda: now)
    source = tmp_path / "plan.json"
    source.write_text(
        json.dumps(
            {
                "asset": str(asset.public_id),
                "code": "INSPECTION",
                "title": "Inspect boiler",
                "anchor": now.isoformat(),
                "interval_days": 30,
                "checklist": ["Check seals", "Record pressure"],
            }
        ),
        encoding="utf-8",
    )
    args = (str(source), "--actor", str(admin.public_id), "--organization", str(org.public_id))
    call_command("configure_maintenance_plan", *args, stdout=StringIO())
    assert not MaintenancePlan.objects.exists()
    call_command("configure_maintenance_plan", *args, "--publish", stdout=StringIO())
    plan = MaintenancePlan.objects.get()
    with pytest.raises(MaintenancePlan.DoesNotExist):
        schedule_due_plan(other.public_id, plan.public_id)
    if connection.vendor == "postgresql":
        ready = Barrier(2)

        def dispatch():
            try:
                ready.wait(timeout=10)
                return dispatch_due_maintenance()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = [workers.submit(dispatch) for _ in range(2)]
            assert sorted(result.result(timeout=20) for result in results) == [0, 1]
    else:
        assert dispatch_due_maintenance() == 1
    assert dispatch_due_maintenance() == 0
    assert WorkOrder.objects.count() == 1
    planned = WorkOrder.objects.get()
    plan.refresh_from_db()
    assert plan.next_due_at == now + timedelta(days=30)

    client = APIClient()
    client.force_authenticate(technician)
    headers = {
        "HTTP_X_TENANT_ID": str(tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(org.public_id),
    }
    url = reverse("work-order", args=[planned.public_id])

    def action(action_name, **data):
        return client.post(url, {"action": action_name, **data}, format="json", **headers)

    assert action("start").status_code == 409
    assert action("assign", assignee=str(outsider.public_id)).status_code == 404
    assert action("assign", assignee=str(technician.public_id)).status_code == 200
    assert action("start").json()["status"] == "IN_PROGRESS"
    assert action("finish", note="Premature").status_code == 409
    window = action(
        "schedule_window", start=now.isoformat(), end=(now + timedelta(hours=1)).isoformat()
    )
    assert window.status_code == 200, window.json()
    assert _suppressed(org, device, now)
    tasks = window.json()["tasks"]
    for task in tasks:
        assert action("complete_task", task=task["id"]).status_code == 200
    completed = action("finish", note="Inspected and recorded pressure.")
    assert completed.json()["status"] == "COMPLETED"
    assert completed.json()["logs"][0]["action"] == "FINISH"
    assert action("cancel", note="Wrong state").status_code == 409

    orders = reverse("work-orders")
    save_workspace(
        org.public_id,
        {
            "navigation": [],
            "dashboards": [],
            "operations_dashboards": [
                {
                    "code": "service",
                    "label": "Service",
                    "widgets": [
                        {
                            "code": code,
                            "kind": kind,
                            "label": kind,
                            "filters": {"equipment": str(asset.public_id), "lookback_hours": 24},
                            "x": index * 4,
                            "y": 0,
                            "width": 4,
                            "height": 2,
                        }
                        for index, (code, kind) in enumerate(
                            (
                                ("open", "open_work_orders"),
                                ("overdue", "overdue_work_orders"),
                                ("by_status", "work_order_status"),
                            )
                        )
                    ],
                }
            ],
        },
        actor=admin,
        publish=True,
    )
    widget = reverse("operations-widget", args=["service", "open"])
    assert client.get(widget, **headers).json()["counts"] == {"open": 0}
    corrective = client.post(
        orders,
        {
            "asset": str(asset.public_id),
            "title": "Repair gasket",
            "priority": "HIGH",
            "due_at": now.isoformat(),
        },
        format="json",
        **headers,
    )
    assert corrective.status_code == 201, corrective.json()
    assert client.get(widget, **headers).json()["counts"] == {"open": 1}
    assert corrective.json()["plan"] is None
    assert (
        len(client.get(orders, {"asset": str(asset.public_id)}, **headers).json()["results"]) == 2
    )
    definition = ReportDefinition.objects.create(
        organization=org,
        code="WORK",
        name="Work order service history",
        data_source="operations",
        handler_key="operations.work_order.v1",
        allowed_formats=["CSV"],
    )
    ReportParameter.objects.create(
        definition=definition, key="order", data_type="STRING", is_required=True
    )
    run = request_report(
        user=technician,
        organization=org,
        definition_id=definition.public_id,
        output_format="CSV",
        parameters={"order": str(planned.public_id)},
    )
    assert generate_report(run.pk, str(tenant.public_id)) == str(run.public_id)
    artifact = report_run_status(technician, org, run.public_id)["artifact_id"]
    stream, _, _ = open_artifact(technician, org, artifact)
    with stream:
        assert b"Inspected and recorded pressure." in stream.read()
    history = ReportDefinition.objects.create(
        organization=org,
        code="SERVICE_HISTORY",
        name="Equipment service history",
        handler_key="operations.equipment_service_history.v1",
        allowed_formats=["CSV"],
    )
    for key, kind in (("asset", "STRING"), ("start", "DATETIME"), ("end", "DATETIME")):
        ReportParameter.objects.create(
            definition=history,
            key=key,
            data_type=kind,
            is_required=True,
        )
    history_run = request_report(
        user=technician,
        organization=org,
        definition_id=history.public_id,
        output_format="CSV",
        parameters={
            "asset": str(asset.public_id),
            "start": (now - timedelta(hours=1)).isoformat(),
            "end": (now + timedelta(hours=1)).isoformat(),
        },
    )
    assert generate_report(history_run.pk, str(tenant.public_id)) == str(history_run.public_id)
    history_artifact = report_run_status(technician, org, history_run.public_id)["artifact_id"]
    history_stream, _, _ = open_artifact(technician, org, history_artifact)
    with history_stream:
        exported = history_stream.read()
        assert b"Inspected and recorded pressure." in exported
        assert b"Repair gasket" in exported
    WorkOrder.objects.bulk_create(
        [
            WorkOrder(
                organization=org,
                asset=asset,
                scope=planned.scope,
                title=f"Bulk {index}",
                due_at=now - timedelta(minutes=1),
            )
            for index in range(120)
        ]
        + [WorkOrder(organization=org, asset=asset, scope={}, title="Invalid scope", due_at=now)]
    )
    for code, expected in (
        ("open", {"open": 121}),
        ("overdue", {"overdue": 120}),
        ("by_status", {"OPEN": 121, "COMPLETED": 1}),
    ):
        summary = reverse("operations-widget", args=["service", code])
        with CaptureQueriesContext(connection) as queries:
            assert client.get(summary, **headers).json()["counts"] == expected
        assert len(queries) < 40
        assert any("COUNT(" in query["sql"] for query in queries)
    role.permissions.remove(Permission.objects.get(codename="view_workorder"))
    assert client.get(url, **headers).status_code == 404
    assert client.get(widget, **headers).status_code == 404
    with pytest.raises(PermissionDenied):
        open_artifact(technician, org, artifact)
    with pytest.raises(PermissionDenied):
        open_artifact(technician, org, history_artifact)


@pytest.mark.postgres
@pytest.mark.django_db
def test_runtime_plan_accumulates_counter_and_rejects_stale_or_reset_data(
    resources, monkeypatch, tmp_path
):
    (tenant, _), (endpoint, _) = resources
    device, org = endpoint.device, endpoint.device.organization
    admin = User.objects.create_superuser(email="runtime-maint-admin@example.test")
    operator = User.objects.create_user(email="runtime-maint-operator@example.test")
    TenantMembership.objects.create(tenant=tenant, user=operator, status="ACTIVE")
    role = Role.objects.create(organization=org, code="RUNTIME", name="Runtime operator")
    role.permissions.add(
        Permission.objects.get(codename="view_numerictelemetry"),
        Permission.objects.get(codename="view_workorder"),
        Permission.objects.get(codename="change_workorder"),
    )
    OrganizationMembership.objects.create(
        user=operator, organization=org, role=role, site=device.site
    )
    feature = "maintenance.work_orders"
    publish_catalog(
        {
            "modules": [{"code": "maintenance", "label": "Maintenance"}],
            "features": [{"code": feature, "label": "Work orders", "module": "maintenance"}],
        },
        actor=admin,
    )
    configure_tenant(tenant.public_id, actor=admin, modules=["maintenance"], features=[feature])
    license = VerifiedLicense(
        license_id=uuid4(),
        tenant_id=tenant.public_id,
        sequence=1,
        issued_at=0,
        not_before=0,
        expires_at=3600,
        modules=frozenset({"maintenance"}),
        features=frozenset({feature}),
        device_capacity=2,
        collector_capacity=0,
    )
    monkeypatch.setattr(
        "apps.licensing.entitlements.evaluate_license",
        lambda _: LicenseEvaluation("VALID", license),
    )
    now = datetime(2025, 3, 1, tzinfo=UTC)
    baseline_at = now - timedelta(seconds=30)
    unit = Unit.objects.create(code="h", name="Hour", symbol="h", dimension="time")
    metric = Metric.objects.create(
        code="runtime_hours",
        name="Runtime hours",
        value_type="NUMERIC",
        semantic="COUNTER",
        canonical_unit=unit,
    )
    measurement = DeviceModelMetric.objects.create(device_model=device.device_model, metric=metric)
    asset = EquipmentAsset.objects.create(
        device=device,
        system=UtilitySystem.objects.create(
            site=device.site,
            utility=Utility.objects.create(code="RUNTIME", name="Runtime"),
            code="runtime-system",
            name="Runtime system",
        ),
        template=EquipmentTemplate.objects.create(
            code="RUNTIME_ASSET",
            name="Runtime asset",
            kind="OTHER",
            device_model=device.device_model,
            measurement_roles={
                "operating_hours": {"required": True, "semantic": "COUNTER", "unit": "h"}
            },
        ),
    )
    EquipmentMeasurementBinding.objects.create(
        asset=asset, device=device, measurement=measurement, role="operating_hours"
    )
    ownership = {
        "observed_tenant_id": tenant.public_id,
        "observed_organization_id": org.public_id,
        "observed_site_id": device.site.public_id,
        "observed_location_id": device.location.public_id if device.location_id else None,
    }

    def reading(at, value, event_key):
        NumericTelemetry.objects.create(
            device=device,
            device_model_metric=measurement,
            observed_at=at,
            value=value,
            quality="GOOD",
            source_protocol="SYNTHETIC",
            event_key=event_key,
            ingestion_batch_id=1,
            **ownership,
        )
        LatestNumericTelemetry.objects.update_or_create(
            device=device,
            device_model_metric=measurement,
            defaults={
                **ownership,
                "observed_at": at,
                "value": value,
                "quality": "GOOD",
                "source_protocol": "SYNTHETIC",
            },
        )

    reading(baseline_at, 10, "runtime-baseline")
    monkeypatch.setattr(
        "apps.maintenance.management.commands.configure_runtime_maintenance.timezone.now",
        lambda: now,
    )
    manifest = {
        "asset": str(asset.public_id),
        "code": "RUNTIME_SERVICE",
        "title": "Runtime service",
        "runtime_role": "operating_hours",
        "runtime_threshold": "1.5",
        "max_age_seconds": 600,
        "max_gap_seconds": 3600,
        "modulus": None,
        "wrap_band": None,
        "evaluation_actor": str(operator.public_id),
        "checklist": [],
    }
    source = tmp_path / "runtime-plan.json"
    source.write_text(json.dumps(manifest), encoding="utf-8")
    args = (str(source), "--actor", str(admin.public_id), "--organization", str(org.public_id))
    call_command("configure_runtime_maintenance", *args, stdout=StringIO())
    call_command("configure_runtime_maintenance", *args, "--publish", stdout=StringIO())
    plan = MaintenancePlan.objects.get(code="RUNTIME_SERVICE")

    first_sample = now + timedelta(minutes=5)
    reading(first_sample, 12, "runtime-due")
    order = schedule_due_plan(
        tenant.public_id, plan.public_id, now=first_sample + timedelta(seconds=10)
    )
    assert order is not None and order.priority == "HIGH"
    assert plan.__class__.objects.get(pk=plan.pk).runtime_accumulated == 2
    assert (
        schedule_due_plan(
            tenant.public_id, plan.public_id, now=first_sample + timedelta(seconds=70)
        )
        is None
    )
    assert WorkOrder.objects.filter(plan=plan).count() == 1

    service_now = first_sample + timedelta(seconds=40)
    monkeypatch.setattr("apps.maintenance.services.orders.timezone.now", lambda: service_now)
    change_work_order(
        operator,
        org,
        order.public_id,
        site=device.site,
        location=None,
        action="assign",
        assignee=operator.public_id,
    )
    change_work_order(
        operator, org, order.public_id, site=device.site, location=None, action="start"
    )
    change_work_order(
        operator,
        org,
        order.public_id,
        site=device.site,
        location=None,
        action="finish",
        note="Service completed with a fresh counter.",
    )
    plan.refresh_from_db()
    assert plan.runtime_baseline_at == first_sample
    assert plan.runtime_accumulated == 0

    next_sample = first_sample + timedelta(minutes=5)
    reading(next_sample, 12.4, "runtime-below-threshold")
    assert (
        schedule_due_plan(tenant.public_id, plan.public_id, now=next_sample + timedelta(seconds=5))
        is None
    )
    assert WorkOrder.objects.filter(plan=plan).count() == 1
    stale_check = next_sample + timedelta(seconds=601)
    assert schedule_due_plan(tenant.public_id, plan.public_id, now=stale_check) is None
    reset_sample = next_sample + timedelta(seconds=700)
    reading(reset_sample, 1, "runtime-counter-reset")
    assert (
        schedule_due_plan(tenant.public_id, plan.public_id, now=reset_sample + timedelta(seconds=5))
        is None
    )
    assert WorkOrder.objects.filter(plan=plan).count() == 1
