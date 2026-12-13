from unittest.mock import patch

import pytest
from apps.catalog.models import DeviceModel, DeviceType, Manufacturer
from apps.configuration.models import CollectionConfigurationRevision
from apps.devices.models import Device, DeviceEndpoint
from apps.organizations.models import Organization, OrganizationUnit, Site
from apps.reports.models import ReportDefinition, ReportRun, ReportSchedule
from apps.reports.tasks import generate_report
from apps.scheduler.models import PollRun
from apps.scheduler.services.runtime import PollRunService
from apps.telemetry.envelopes import TelemetryEnvelope
from apps.telemetry.models import IngestionBatch
from apps.telemetry.services.ingestion import TelemetryIngestionService
from apps.tenancy.models import Tenant
from apps.tenancy.worker_scope import WorkerScopeError
from django.utils import timezone

pytestmark = [pytest.mark.postgres, pytest.mark.django_db]


@pytest.fixture
def resources():
    tenants = [Tenant.objects.create(code=code, name=code) for code in ("one", "two")]
    model = DeviceModel.objects.create(
        manufacturer=Manufacturer.objects.create(code="M", name="M"),
        device_type=DeviceType.objects.create(code="T", name="T"),
        model_number="1",
        name="Room monitor",
    )
    endpoints = []
    for tenant in tenants:
        org = Organization.objects.create(code=tenant.code, name=tenant.name, tenant=tenant)
        concern = OrganizationUnit.objects.create(
            organization=org, type="CONCERN", code="C", name="Concern"
        )
        site = Site.objects.create(organization=org, concern=concern, code="S", name="Site")
        device = Device.objects.create(
            organization=org, site=site, device_model=model, code="D", name="Device"
        )
        endpoints.append(
            DeviceEndpoint.objects.create(
                device=device, protocol="SNMP", address="test.example", port=161
            )
        )
    return tenants, endpoints


def test_poll_claim_rejects_wrong_tenant_protocol_and_endpoint(resources):
    (tenant, other), (endpoint, foreign) = resources
    revision = CollectionConfigurationRevision.objects.create(
        device=endpoint.device, revision=1, snapshot={}, checksum="test"
    )
    run = PollRun.objects.create(
        endpoint=endpoint,
        device=endpoint.device,
        configuration_revision=revision,
        scheduled_for=timezone.now(),
    )
    assert PollRunService.claim(run.pk, tenant_id=other.public_id, protocol="SNMP") is None
    assert PollRunService.claim(run.pk, tenant_id=tenant.public_id, protocol="MODBUS_TCP") is None
    PollRun.objects.filter(pk=run.pk).update(endpoint=foreign)
    assert PollRunService.claim(run.pk, tenant_id=tenant.public_id, protocol="SNMP") is None
    run.refresh_from_db()
    assert run.attempt_count == 0
    PollRun.objects.filter(pk=run.pk).update(endpoint=endpoint)
    assert PollRunService.claim(run.pk, tenant_id=tenant.public_id, protocol="SNMP")[0].pk == run.pk


def test_ingestion_rejects_foreign_device_before_creating_batch(resources):
    (tenant, _), (endpoint, foreign) = resources
    envelope = TelemetryEnvelope.numeric(
        device_id=foreign.device_id,
        device_model_metric_id=9999,
        observed_at=timezone.now(),
        value=1,
        source_protocol="SNMP",
    )
    with pytest.raises(WorkerScopeError, match="Measurements"):
        TelemetryIngestionService.ingest(
            [envelope], "SNMP", tenant_id=tenant.public_id, endpoint_id=endpoint.pk
        )
    assert not IngestionBatch.objects.exists()


def test_report_task_rejects_legacy_schedule_without_an_owner(resources, settings, tmp_path):
    (tenant, other), (endpoint, _) = resources
    settings.REPORT_STORAGE_ROOT = tmp_path
    settings.OBJECT_STORAGE_BACKEND = "local"
    org = endpoint.device.organization
    definition = ReportDefinition.objects.create(
        organization=org, code="D", name="Daily", handler_key="test"
    )
    schedule = ReportSchedule.objects.create(
        organization=org, definition=definition, cron_expression="0 * * * *", output_format="CSV"
    )
    run = ReportRun.objects.create(
        organization=org,
        definition=definition,
        schedule=schedule,
        trigger_type="SCHEDULED",
        status="QUEUED",
        output_format="CSV",
        requested_at=timezone.now(),
    )
    assert generate_report(run.pk, str(other.public_id)) is None
    assert not run.artifacts.exists()
    assert generate_report(run.pk, str(tenant.public_id)) is None
    run.refresh_from_db()
    assert run.error_code == "REPORT_SCOPE_OR_PARAMETERS"
    assert not run.artifacts.exists()


def test_notification_dispatch_excludes_cross_tenant_channel(resources, settings):
    settings.NOTIFICATION_DELIVERY_ENABLED = True
    from apps.alerts.models import AlertInstance, AlertRule
    from apps.notifications.models import NotificationChannel, NotificationDelivery
    from apps.notifications.tasks import dispatch_pending

    _, (endpoint, foreign) = resources
    org = endpoint.device.organization
    now = timezone.now()
    rule = AlertRule.objects.create(organization=org, code="R", name="Rule")
    alert = AlertInstance.objects.create(
        organization=org,
        rule=rule,
        dedup_key="test",
        title="Test",
        first_triggered_at=now,
        last_triggered_at=now,
    )
    channel = NotificationChannel.objects.create(
        organization=foreign.device.organization, code="C", name="Channel", channel_type="EMAIL"
    )
    from apps.users.models import User

    receiver = User.objects.create_user(email="foreign-notification@example.test")
    delivery = NotificationDelivery.objects.create(
        alert=alert,
        channel=channel,
        event_type="OPEN",
        idempotency_key="test",
        scheduled_for=now,
        recipient_user=receiver,
    )
    with patch(
        "apps.notifications.services.reliable_delivery.NotificationProviderRegistry.deliver"
    ) as provider:
        assert dispatch_pending() == 0
        provider.assert_not_called()
    delivery.refresh_from_db()
    assert delivery.attempt_count == 0


@pytest.mark.parametrize("value_type", ["NUMERIC", "STATE"])
def test_ingestion_counts_duplicates_and_preserves_latest(resources, value_type):
    from dataclasses import replace
    from datetime import timedelta

    from apps.metrics.models import DeviceModelMetric, Metric
    from apps.telemetry.models import (
        LatestNumericTelemetry,
        LatestStateTelemetry,
        NumericTelemetry,
        StateTelemetry,
    )

    (tenant, _), (endpoint, _) = resources
    if value_type == "NUMERIC":
        envelope, history_model, latest_model = (
            TelemetryEnvelope.numeric,
            NumericTelemetry,
            LatestNumericTelemetry,
        )
        values = (24.0, 21.0, 99.0, 30.0, 31.0)
    else:
        envelope, history_model, latest_model = (
            TelemetryEnvelope.state,
            StateTelemetry,
            LatestStateTelemetry,
        )
        values = ("running", "stopped", "ignored", "idle", "fault")
    first_value, older_value, rejected_value, middle_value, latest_value = values
    metric = DeviceModelMetric.objects.create(
        metric=Metric.objects.create(
            code="sample",
            name="Sample",
            semantic="GAUGE" if value_type == "NUMERIC" else "STATE",
            value_type=value_type,
        ),
        device_model=endpoint.device.device_model,
    )
    newest = envelope(
        device_id=endpoint.device_id,
        device_model_metric_id=metric.pk,
        observed_at=timezone.now(),
        value=first_value,
        source_protocol="SNMP",
    )
    earlier = replace(
        newest, observed_at=newest.observed_at - timedelta(seconds=30), value=older_value
    )
    args = {"tenant_id": tenant.public_id, "endpoint_id": endpoint.pk}
    first = TelemetryIngestionService.ingest([newest, newest], "SNMP", **args)
    second = TelemetryIngestionService.ingest(
        [earlier, replace(newest, value=rejected_value)], "SNMP", **args
    )
    assert (first.inserted, first.duplicates, second.inserted, second.duplicates) == (1, 1, 1, 1)
    assert history_model.objects.count() == 2
    assert latest_model.objects.get().value == first_value
    # A newer batch with several samples advances to its newest sample only.
    later = [
        replace(newest, observed_at=newest.observed_at + timedelta(seconds=offset), value=value)
        for offset, value in ((60, middle_value), (90, latest_value), (75, rejected_value))
    ]
    later[1] = replace(later[1], quality="BAD")
    third = TelemetryIngestionService.ingest(later, "SNMP", **args)
    latest = latest_model.objects.get()
    assert (third.inserted, third.duplicates) == (3, 0)
    assert (latest.value, latest.observed_at, latest.quality) == (
        latest_value,
        newest.observed_at + timedelta(seconds=90),
        "BAD",
    )
    assert history_model.objects.count() == 5
    assert str(latest.observed_tenant_id) == str(tenant.public_id)
    assert str(latest.observed_site_id) == str(endpoint.device.site.public_id)

    newer = replace(newest, observed_at=newest.observed_at + timedelta(minutes=2))
    original_save = IngestionBatch.save

    def fail_completion(batch, *args, **kwargs):
        if kwargs.get("update_fields"):
            raise RuntimeError("completion failure")
        return original_save(batch, *args, **kwargs)

    with (
        patch.object(IngestionBatch, "save", fail_completion),
        pytest.raises(RuntimeError, match="completion failure"),
    ):
        TelemetryIngestionService.ingest([newer], "SNMP", **args)
    assert IngestionBatch.objects.count() == 3
    assert history_model.objects.count() == 5
    assert latest_model.objects.get().observed_at == latest.observed_at


def test_bacnet_inventory_requires_controller_tenant_and_is_idempotent(resources):
    from apps.devices.inventory import import_inventory
    from apps.devices.models import BacnetController
    from apps.users.models import User

    (tenant, other), (endpoint, _) = resources
    actor = User.objects.create_superuser(email="inventor@example.com")
    endpoint.protocol = "BACNET_IP"
    endpoint.save(update_fields=["protocol"])
    controller = BacnetController.objects.create(
        endpoint=endpoint, host="192.0.2.5", device_instance=1
    )
    rows = [{"object_type": 0, "object_instance": 4, "property_identifier": 85, "name": "Temp"}]
    arguments = {"actor": actor, "controller_id": controller.public_id, "rows": rows}
    with pytest.raises(BacnetController.DoesNotExist):
        import_inventory(tenant_id=other.public_id, **arguments)
    assert import_inventory(tenant_id=tenant.public_id, **arguments) == 1
    assert import_inventory(tenant_id=tenant.public_id, **arguments) == 0
    assert controller.points.get().name == "Temp"


def test_tenant_catalog_changes_are_scoped_and_dependent(resources):
    from apps.capabilities.services import configure_tenant, publish_catalog, tenant_capabilities
    from apps.users.models import User
    from django.core.exceptions import PermissionDenied

    (tenant, other), _ = resources
    actor = User.objects.create_superuser(email="catalog@example.com")
    member = User.objects.create_user(email="member@example.com")
    document = {
        "modules": [{"code": "monitoring", "label": "Monitoring"}],
        "features": [{"code": "monitoring.read", "label": "Read", "module": "monitoring"}],
    }
    with pytest.raises(PermissionDenied):
        publish_catalog(document, actor=member)
    publish_catalog(document, actor=actor)
    with pytest.raises(ValueError, match="dependencies"):
        configure_tenant(tenant.public_id, modules=[], features=["monitoring.read"], actor=actor)
    configure_tenant(
        tenant.public_id, modules=["monitoring"], features=["monitoring.read"], actor=actor
    )
    with pytest.raises(ValueError, match="unknown"):
        publish_catalog({"modules": [], "features": []}, actor=actor)
    assert tenant_capabilities(tenant) == ({"monitoring"}, {"monitoring.read"})
    assert tenant_capabilities(other) == (set(), set())


def test_artifact_download_authorizes_and_rejects_stored_path_override(
    resources, settings, tmp_path, monkeypatch
):
    from apps.audit.models import AuditEvent
    from apps.organizations.models import OrganizationMembership, Role
    from apps.reports.models import ReportArtifact
    from apps.reports.services.access import open_artifact
    from apps.tenancy.models import MembershipStatus, TenantMembership
    from apps.users.models import User
    from django.contrib.auth.models import Permission
    from django.core.exceptions import PermissionDenied

    (tenant, _), (endpoint, foreign) = resources
    from .license_evidence import licensed

    licensed(monkeypatch, tenant)
    settings.REPORT_STORAGE_ROOT = tmp_path
    org = endpoint.device.organization
    user = User.objects.create_user(email="report@example.com")
    TenantMembership.objects.create(tenant=tenant, user=user, status=MembershipStatus.ACTIVE)
    role = Role.objects.create(organization=org, code="REPORT", name="Report reader")
    role.permissions.add(
        Permission.objects.get(content_type__app_label="reports", codename="view_reportartifact")
    )
    grant = OrganizationMembership.objects.create(
        user=user, organization=org, role=role, site=endpoint.device.site
    )
    definition = ReportDefinition.objects.create(organization=org, code="D", name="Daily")
    run = ReportRun.objects.create(
        organization=org,
        definition=definition,
        status="SUCCEEDED",
        output_format="CSV",
        requested_at=timezone.now(),
    )
    storage_key = f"reports/{tenant.public_id}/{run.public_id}.csv"
    path = tmp_path / storage_key
    path.parent.mkdir(parents=True)
    path.write_bytes(b"temperature\n23\n")
    artifact = ReportArtifact.objects.create(
        report_run=run,
        storage_backend="LOCAL",
        storage_key=storage_key,
        file_name=path.name,
        content_type="text/csv",
        file_size=15,
        checksum_sha256="test",
    )
    with pytest.raises(PermissionDenied):
        open_artifact(user, org, artifact.public_id)
    with pytest.raises(PermissionDenied):
        open_artifact(user, foreign.device.organization, artifact.public_id)
    grant.site = None
    grant.save()
    stream, filename, content_type = open_artifact(user, org, artifact.public_id)
    with stream:
        assert stream.read() == b"temperature\n23\n"
    assert (filename, content_type) == (path.name, "text/csv")
    assert AuditEvent.objects.filter(action="DOWNLOAD", actor_user=user, organization=org).exists()
    artifact.storage_key = "reports/../../outside.csv"
    artifact.save(update_fields=["storage_key"])
    with pytest.raises(FileNotFoundError):
        open_artifact(user, org, artifact.public_id)


def test_license_import_is_idempotent_and_rejects_rollback(resources):
    import json
    from uuid import uuid4

    from apps.licensing.models import Installation
    from apps.licensing.services import import_license
    from apps.users.models import User
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    (tenant, other), _ = resources
    installation = Installation.objects.create()
    admin = User.objects.create_superuser(email="licensing@example.com")
    key = Ed25519PrivateKey.generate()
    now = int(timezone.now().timestamp())
    data = {
        "version": 1,
        "algorithm": "Ed25519",
        "key_id": "test",
        "license_id": str(uuid4()),
        "installation_id": str(installation.public_id),
        "tenant_id": str(tenant.public_id),
        "sequence": 2,
        "issued_at": now - 10,
        "not_before": now - 5,
        "expires_at": now + 60,
        "modules": [],
        "features": [],
        "device_capacity": 10,
        "collector_capacity": 1,
    }
    payload = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    signature = key.sign(payload)
    arguments = {"actor": admin, "trusted_keys": {"test": key.public_key()}}
    with pytest.raises(ValueError, match="another tenant"):
        import_license(payload, signature, tenant_id=other.public_id, **arguments)
    saved = import_license(payload, signature, tenant_id=tenant.public_id, **arguments)
    assert (
        import_license(payload, signature, tenant_id=tenant.public_id, **arguments).pk == saved.pk
    )
    older = json.dumps({**data, "sequence": 1}, sort_keys=True, separators=(",", ":")).encode()
    with pytest.raises(ValueError, match="sequence"):
        import_license(older, key.sign(older), tenant_id=tenant.public_id, **arguments)


def test_report_router_validates_request_and_rechecks_permission(resources, settings, monkeypatch):
    from apps.organizations.models import OrganizationMembership, Role
    from apps.tenancy.models import MembershipStatus, TenantMembership
    from apps.users.models import User
    from django.contrib.auth.models import Permission
    from rest_framework.test import APIClient

    settings.REPORT_API_ENABLED = True
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    (tenant, other), (endpoint, _) = resources
    from .license_evidence import licensed

    licensed(monkeypatch, tenant)
    organization = endpoint.device.organization
    user = User.objects.create_user(email="report-runner@example.test")
    TenantMembership.objects.create(tenant=tenant, user=user, status=MembershipStatus.ACTIVE)
    role = Role.objects.create(organization=organization, code="REPORT", name="Report writer")
    role.permissions.add(
        Permission.objects.get(content_type__app_label="reports", codename="add_reportrun")
    )
    grant = OrganizationMembership.objects.create(user=user, organization=organization, role=role)
    definition = ReportDefinition.objects.create(
        organization=organization, code="Q", name="Qualification", allowed_formats=["CSV"]
    )
    request = {"definition_id": str(definition.public_id), "output_format": "CSV", "parameters": {}}
    headers = {
        "HTTP_X_TENANT_ID": str(tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(organization.public_id),
    }
    client = APIClient()
    path = "/api/v1/reports/runs/"
    assert client.post(path, request, format="json", **headers).status_code == 401
    client.force_authenticate(user)
    assert (
        client.post(
            path, request, format="json", **{**headers, "HTTP_X_TENANT_ID": str(other.public_id)}
        ).status_code
        == 403
    )
    assert (
        client.post(
            path, {**request, "parameters": {"unchecked": True}}, format="json", **headers
        ).status_code
        == 400
    )
    with patch("api.v1.reports.transaction.on_commit") as enqueue:
        response = client.post(path, request, format="json", **headers)
        enqueue.assert_called_once()
    assert response.status_code == 202
    run = ReportRun.objects.get(public_id=response.json()["id"])
    grant.is_active = False
    grant.save(update_fields=["is_active"])
    assert generate_report(run.pk, str(tenant.public_id)) is None
    run.refresh_from_db()
    assert run.status == "FAILED"
    assert run.error_code == "REPORT_SCOPE_OR_PARAMETERS"
