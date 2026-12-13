from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from apps.organizations.models import OrganizationMembership, Role
from apps.reports.models import ReportDefinition, ReportParameter, ReportRun, ReportSchedule
from apps.reports.services.access import may_run_organization_report
from apps.reports.services.core import ReportDataset
from apps.reports.services.scheduling import next_slot
from apps.reports.services.scoped_handlers import INTERACTIVE_REPORTS
from apps.reports.tasks import dispatch_due_reports, generate_report
from apps.tenancy.models import TenantMembership
from apps.users.models import User
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from .license_evidence import licensed
from .test_worker_tenant_scope import resources as resources


def test_recurrence_skips_spring_gap_and_uses_first_fall_slot():
    assert next_slot("30 2 * * *", "America/New_York", datetime(2026, 3, 8, tzinfo=UTC)) == (
        datetime(2026, 3, 9, 6, 30, tzinfo=UTC)
    )
    first = datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
    assert next_slot("30 1 * * *", "America/New_York", first - timedelta(hours=1)) == first
    assert next_slot("30 1 * * *", "America/New_York", first) == (
        datetime(2026, 11, 2, 6, 30, tzinfo=UTC)
    )


@pytest.mark.postgres
@pytest.mark.django_db(transaction=True)
def test_scheduled_report_run_rechecks_execution_and_artifact_permissions(
    resources,
    settings,
    tmp_path,
    monkeypatch,
    django_capture_on_commit_callbacks,
):
    settings.REPORT_API_ENABLED = True
    settings.REPORT_STORAGE_ROOT = tmp_path
    settings.OBJECT_STORAGE_BACKEND = "local"
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    (tenant, other), (endpoint, _) = resources
    org = endpoint.device.organization
    licensed(monkeypatch, tenant)
    actor = User.objects.create_user(email="report-owner@example.test")
    TenantMembership.objects.create(tenant=tenant, user=actor, status="ACTIVE")
    role = Role.objects.create(organization=org, code="REPORT", name="Report owner")
    source = Permission.objects.get(codename="view_device")
    role.permissions.add(
        source, *Permission.objects.filter(codename__in=["add_reportrun", "view_reportartifact"])
    )
    OrganizationMembership.objects.create(user=actor, organization=org, role=role)
    definition = ReportDefinition.objects.create(
        organization=org,
        code="S",
        name="Scheduled",
        handler_key="test.schedule",
        allowed_formats=["CSV"],
    )
    for key in ("start", "end"):
        ReportParameter.objects.create(
            definition=definition, key=key, data_type="DATETIME", is_required=True
        )

    def authorize(user, organization, params):
        if not may_run_organization_report(user, organization, "devices.view_device"):
            raise PermissionDenied

    dataset = Mock(return_value=ReportDataset(("value",), (("fixture",),)))
    monkeypatch.setitem(INTERACTIVE_REPORTS, definition.handler_key, (authorize, dataset))
    publish = Mock()
    monkeypatch.setattr(generate_report, "delay", publish)
    client = APIClient()
    client.force_authenticate(actor)
    headers = {
        "HTTP_X_TENANT_ID": str(tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(org.public_id),
    }
    response = client.post(
        reverse("report-schedule-create"),
        {
            "definition_id": str(definition.public_id),
            "name": "Daily",
            "expression": "0 7 * * *",
            "zone": "Asia/Dhaka",
            "output_format": "CSV",
            "parameters": {},
            "lookback_hours": 24,
        },
        format="json",
        **headers,
    )
    assert response.status_code == 201, response.data
    schedule = ReportSchedule.objects.get(public_id=response.data["id"])
    assert not schedule.is_active
    activation = reverse("report-schedule-activation", args=[schedule.public_id])
    assert client.post(activation, {"active": True}, format="json", **headers).status_code == 200

    def dispatch_at(slot):
        ReportSchedule.objects.filter(pk=schedule.pk).update(next_run_at=slot)
        with django_capture_on_commit_callbacks(execute=True):
            assert dispatch_due_reports() == 1
            assert dispatch_due_reports() == 0
        return ReportRun.objects.get(schedule=schedule, scheduled_for=slot)

    slot = timezone.now() - timedelta(hours=1)
    denied = dispatch_at(slot)
    assert denied.requested_by == actor
    assert datetime.fromisoformat(denied.parameters["end"]) == slot
    assert datetime.fromisoformat(denied.parameters["start"]) == slot - timedelta(hours=24)
    role.permissions.remove(source)
    assert generate_report(denied.pk, str(tenant.public_id)) is None
    assert not denied.artifacts.exists()
    dataset.assert_not_called()
    role.permissions.add(source)
    run = dispatch_at(slot + timedelta(minutes=5))
    publish.assert_any_call(run.pk, str(tenant.public_id))
    assert generate_report(run.pk, str(other.public_id)) is None
    assert generate_report(run.pk, str(tenant.public_id)) == str(run.public_id)
    assert generate_report(run.pk, str(tenant.public_id)) is None
    dataset.assert_called_once()
    artifact = run.artifacts.get()
    assert (tmp_path / artifact.storage_key).is_file()
    progress = f"/api/v1/reports/runs/{run.public_id}/"
    download = f"/api/v1/reports/artifacts/{artifact.public_id}/"
    assert client.get(progress, **headers).json()["artifact_id"] == str(artifact.public_id)
    response = client.get(download, **headers)
    assert response.status_code == 200
    response.close()
    history = reverse("report-schedule-history", args=[schedule.public_id])
    assert len(client.get(history, **headers).json()) == 2
    role.permissions.remove(source)
    assert client.get(progress, **headers).status_code == 403
    assert client.get(download, **headers).status_code == 403
    assert client.get(history, **headers).json() == []
    role.permissions.add(source)
    replacement = "test.replacement"
    monkeypatch.setitem(INTERACTIVE_REPORTS, replacement, (authorize, dataset))
    ReportDefinition.objects.filter(pk=definition.pk).update(handler_key=replacement)
    assert client.get(progress, **headers).status_code == 403
    assert client.get(download, **headers).status_code == 403
    assert client.post(activation, {"active": False}, format="json", **headers).status_code == 200
