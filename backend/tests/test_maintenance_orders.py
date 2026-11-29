import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from io import StringIO
from threading import Barrier
from uuid import uuid4

import pytest
from apps.alerts.services.numeric_evaluation import _suppressed
from apps.capabilities.services import configure_tenant, publish_catalog
from apps.catalog.models import Utility
from apps.configuration.models import EquipmentAsset, EquipmentTemplate, UtilitySystem
from apps.licensing.entitlements import LicenseEvaluation
from apps.licensing.verification import VerifiedLicense
from apps.maintenance.models import MaintenancePlan, WorkOrder
from apps.maintenance.services.orders import schedule_due_plan
from apps.maintenance.tasks import dispatch_due_maintenance
from apps.organizations.models import OrganizationMembership, Role
from apps.reports.models import ReportDefinition, ReportParameter
from apps.reports.services.access import open_artifact, report_run_status
from apps.reports.services.interactive import request_report
from apps.reports.tasks import generate_report
from apps.tenancy.models import TenantMembership
from apps.users.models import User
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.db import connection, connections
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
        "apps.capabilities.effective.evaluate_license",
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
    role.permissions.remove(Permission.objects.get(codename="view_workorder"))
    assert client.get(url, **headers).status_code == 404
    with pytest.raises(PermissionDenied):
        open_artifact(technician, org, artifact)
