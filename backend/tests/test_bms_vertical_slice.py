import base64
import hashlib
import json
from contextlib import nullcontext
from datetime import timedelta
from io import StringIO
from types import SimpleNamespace
from uuid import uuid4

import pytest
from apps.capabilities.services import configure_tenant, publish_catalog
from apps.devices.models import BacnetController
from apps.edge.models import EdgeCollector
from apps.edge.services import change_credential, publish_controller, register_collector
from apps.licensing.models import Installation
from apps.licensing.services import import_license
from apps.metrics.models import DeviceModelMetric, Metric
from apps.organizations.models import Location, OrganizationMembership, Role
from apps.telemetry.models import NumericTelemetry
from apps.tenancy.models import MembershipStatus, TenantMembership
from apps.users.models import User
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.utils import timezone
from rest_framework.test import APIClient

from .test_secret_files import assert_owner_only
from .test_worker_tenant_scope import resources as resources

pytestmark = [pytest.mark.postgres, pytest.mark.django_db]


def test_collector_throttle_isolates_verified_machines_at_one_source(resources, settings):
    settings.EDGE_API_ENABLED = True
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    (_, _), (first_endpoint, second_endpoint) = resources
    token_a, token_b = "a" * 43, "b" * 43

    def collector(endpoint, token):
        return EdgeCollector.objects.create(
            site=endpoint.device.site,
            name="Throttle fixture",
            token_digest=hashlib.sha256(token.encode("ascii")).hexdigest(),
        )

    first, second = collector(first_endpoint, token_a), collector(second_endpoint, token_b)
    client = APIClient()

    def heartbeat(target, token, source="192.0.2.1"):
        return client.post(
            f"/api/v1/edge/v1/{target.public_id}/heartbeat/",
            secure=True,
            HTTP_AUTHORIZATION=f"Edge {token}",
            REMOTE_ADDR=source,
        )

    # A caller knowing another collector's UUID cannot debit that collector's budget.
    assert heartbeat(second, token_a).status_code == 403
    for _ in range(30):
        assert heartbeat(first, token_a).status_code == 204
    assert heartbeat(first, token_a).status_code == 429
    assert heartbeat(second, token_b).status_code == 204

    # Invalid credentials still share an anonymous source limit across collector IDs.
    for index in range(30):
        target = first if index % 2 else second
        assert heartbeat(target, "c" * 43, "192.0.2.2").status_code == 403
    assert heartbeat(second, "c" * 43, "192.0.2.2").status_code == 429
    assert heartbeat(second, token_b).status_code == 204


@pytest.mark.parametrize(
    "hypertables",
    [
        pytest.param(False, id="postgres"),
        pytest.param(True, id="timescale", marks=pytest.mark.timescale),
    ],
)
def test_bms_collector_to_scoped_telemetry(resources, settings, hypertables, tmp_path, monkeypatch):
    if hypertables:
        assert connection.settings_dict["NAME"] == "test_common_ums_qualification"
        assert connection.settings_dict["HOST"] == "127.0.0.1"
        assert str(connection.settings_dict["PORT"]) == "55432"
        call_command("configure_timescale")
        call_command("verify_timescale_policies")
    settings.EDGE_API_ENABLED = True
    settings.BMS_TELEMETRY_API_ENABLED = True
    settings.WORKSPACE_API_ENABLED = True
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    (tenant, other), (endpoint, foreign_endpoint) = resources
    admin = User.objects.create_superuser(email="platform@example.test")
    reader = User.objects.create_user(email="viewer@example.test")
    device = endpoint.device
    site, org = device.site, device.organization
    building = Location.objects.create(site=site, code="BLD", name="Building")
    floor = Location.objects.create(site=site, parent_location=building, code="F1", name="Floor")
    device.location = floor
    device.save()
    TenantMembership.objects.create(tenant=tenant, user=reader, status=MembershipStatus.ACTIVE)
    role = Role.objects.create(organization=org, code="BMS_READ", name="BMS read")
    role.permissions.set(
        Permission.objects.filter(
            content_type__app_label="telemetry",
            codename__in=("view_latestnumerictelemetry", "view_numerictelemetry"),
        )
        | Permission.objects.filter(
            content_type__app_label="organizations", codename="view_location"
        )
    )
    OrganizationMembership.objects.create(
        user=reader, organization=org, location=building, role=role
    )
    publish_catalog(
        {
            "modules": [{"code": "bms", "label": "Monitoring"}],
            "features": [
                {"code": "bms.edge", "label": "Collectors", "module": "bms"},
                {
                    "code": "bms.telemetry",
                    "label": "Readings",
                    "module": "bms",
                    "dependencies": ["bms.edge"],
                },
            ],
        },
        actor=admin,
    )
    configure_tenant(
        tenant.public_id, actor=admin, modules=["bms"], features=["bms.edge", "bms.telemetry"]
    )
    installation = Installation.objects.create()
    vendor = Ed25519PrivateKey.generate()
    settings.LICENSE_VERIFICATION_KEYS = json.dumps(
        {"test": base64.b64encode(vendor.public_key().public_bytes_raw()).decode()}
    )
    now = int(timezone.now().timestamp())
    payload = json.dumps(
        {
            "version": 1,
            "algorithm": "Ed25519",
            "key_id": "test",
            "license_id": str(uuid4()),
            "installation_id": str(installation.public_id),
            "tenant_id": str(tenant.public_id),
            "sequence": 1,
            "issued_at": now - 60,
            "not_before": now - 60,
            "expires_at": now + 3600,
            "modules": ["bms"],
            "features": ["bms.edge", "bms.telemetry"],
            "device_capacity": 1,
            "collector_capacity": 1,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    import_license(
        payload,
        vendor.sign(payload),
        actor=admin,
        tenant_id=tenant.public_id,
        trusted_keys={"test": vendor.public_key()},
    )
    point_bindings = []
    for index, name in enumerate(("Temperature", "Humidity", "CO2", "Equipment state")):
        numeric = index != 3
        binding = DeviceModelMetric.objects.create(
            device_model=device.device_model,
            metric=Metric.objects.create(
                code=f"bms_{index}",
                name=name,
                semantic="GAUGE" if numeric else "STATE",
                value_type="NUMERIC" if numeric else "STATE",
            ),
        )
        point_bindings.append(
            {
                "object_type": 0,
                "object_instance": index,
                "property_identifier": 85,
                "name": name,
                "metric": str(binding.public_id),
            }
        )
    manifest = tmp_path / "controller.json"
    manifest.write_text(
        json.dumps(
            {
                "controller": {"host": "192.0.2.10", "device_instance": 50},
                "points": point_bindings,
            }
        ),
        encoding="utf-8",
    )
    args = (
        str(manifest),
        "--actor",
        str(admin.public_id),
        "--tenant",
        str(tenant.public_id),
        "--device",
        str(device.public_id),
    )
    preview = StringIO()
    call_command("configure_bacnet", *args, stdout=preview)
    assert json.loads(preview.getvalue())["new_points"] == 4
    assert not device.endpoints.filter(protocol="BACNET_IP").exists()
    applied = StringIO()
    call_command("configure_bacnet", *args, "--apply", stdout=applied)
    controller = BacnetController.objects.get(
        public_id=json.loads(applied.getvalue())["controller"]
    )
    assert controller.points.count() == 4
    repeated = StringIO()
    call_command("configure_bacnet", *args, "--apply", stdout=repeated)
    assert json.loads(repeated.getvalue())["new_points"] == 0
    actor_args = ("--actor", str(admin.public_id), "--tenant", str(tenant.public_id))
    credentials = tmp_path / "collector.json"
    registered = StringIO()
    call_command(
        "configure_edge",
        *actor_args,
        "register",
        "--site",
        str(site.public_id),
        "--name",
        "Floor gateway",
        "--credential-out",
        str(credentials),
        stdout=registered,
    )
    collector = EdgeCollector.objects.get(public_id=json.loads(registered.getvalue())["collector"])
    secret = json.loads(credentials.read_text(encoding="utf-8"))["token"]
    assert_owner_only(credentials)
    assert secret not in registered.getvalue()
    with pytest.raises(CommandError):
        call_command(
            "configure_edge",
            *actor_args,
            "rotate",
            "--collector",
            str(collector.public_id),
            "--credential-out",
            str(credentials),
        )
    with pytest.raises(PermissionDenied):
        register_collector(
            actor=admin, tenant_id=tenant.public_id, site_id=site.public_id, name="Over capacity"
        )
    published = StringIO()
    call_command(
        "configure_edge",
        *actor_args,
        "publish",
        "--collector",
        str(collector.public_id),
        "--controller",
        str(controller.public_id),
        stdout=published,
    )
    revision = collector.revisions.get(number=json.loads(published.getvalue())["revision"])

    client = APIClient()
    headers = {"HTTP_AUTHORIZATION": f"Edge {secret}", "secure": True}
    root = f"/api/v1/edge/v1/{collector.public_id}"
    assert (
        client.get(f"{root}/configuration/", HTTP_AUTHORIZATION="Bearer user-token").status_code
        == 403
    )
    assert client.post(f"{root}/heartbeat/", **headers).status_code == 204
    collector.refresh_from_db()
    assert collector.last_heartbeat_at is not None
    assert client.get(f"{root}/configuration/", **headers).json()["read_only"] is True
    point = controller.points.get(object_instance=0)
    measured = timezone.now()
    observation = {
        "point_id": str(point.public_id),
        "observed_at": measured.isoformat(),
        "quality": "GOOD",
        "value": 23.5,
    }
    batch = {"batch_id": str(uuid4()), "revision": revision.number, "observations": [observation]}

    def submit(data):
        return client.post(f"{root}/batches/", data, format="json", **headers)

    assert submit(batch).status_code == 409
    assert (
        client.post(
            f"{root}/acknowledgment/", {"revision": revision.number}, format="json", **headers
        ).status_code
        == 204
    )
    revision.refresh_from_db()
    measured = timezone.now()
    observation["observed_at"] = measured.isoformat()
    accepted = submit(batch)
    assert accepted.status_code == 200
    assert accepted.json()["inserted"] == 1
    assert submit(batch).json() == accepted.json()
    assert submit({**batch, "observations": [{**observation, "value": 500}]}).status_code == 409
    assert (
        submit(
            {
                **batch,
                "batch_id": str(uuid4()),
                "observations": [{**observation, "point_id": str(uuid4())}],
            }
        ).status_code
        == 409
    )
    predates_configuration = (revision.created_at - timedelta(seconds=1)).isoformat()
    assert (
        submit(
            {
                **batch,
                "batch_id": str(uuid4()),
                "observations": [{**observation, "observed_at": predates_configuration}],
            }
        ).status_code
        == 409
    )
    older = revision.acknowledged_at + (measured - revision.acknowledged_at) / 2
    assert (
        submit(
            {
                **batch,
                "batch_id": str(uuid4()),
                "observations": [{**observation, "observed_at": older.isoformat(), "value": 20}],
            }
        ).json()["inserted"]
        == 1
    )

    user_headers = {
        "HTTP_X_TENANT_ID": str(tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(org.public_id),
    }
    latest = f"/api/v1/bms/devices/{device.public_id}/latest/"
    assert client.get(latest, **headers, **user_headers).status_code == 401
    client.force_authenticate(reader)
    assert client.get(latest, **user_headers).json()["results"][0]["value"] == 23.5
    persisted = NumericTelemetry.objects.get(device=device, observed_at=measured)
    assert persisted.observed_tenant_id == tenant.public_id
    assert persisted.observed_location_id == floor.public_id
    NumericTelemetry.objects.create(
        device=device,
        device_model_metric=point.metric,
        observed_at=measured + timedelta(seconds=1),
        value=99,
        source_protocol="BACNET_IP",
        event_key="prior-unverified-observation",
        ingestion_batch_id=persisted.ingestion_batch_id,
    )
    historical = client.get(
        f"/api/v1/bms/devices/{device.public_id}/history/",
        {
            "metric": str(point.metric.public_id),
            "start": older.isoformat(),
            "end": (measured + timedelta(minutes=1)).isoformat(),
        },
        **user_headers,
    )
    assert [row["value"] for row in historical.json()["results"]] == [23.5, 20]
    assert (
        client.get(
            f"/api/v1/bms/devices/{foreign_endpoint.device.public_id}/latest/", **user_headers
        ).status_code
        == 404
    )
    assert (
        client.get(latest, **{**user_headers, "HTTP_X_TENANT_ID": str(other.public_id)}).status_code
        == 403
    )
    _check_workspace_and_report(
        client, settings, admin, reader, org, site, floor, device, point, user_headers, older
    )
    client.force_authenticate(None)
    buffered_at = timezone.now()
    new_revision = publish_controller(
        actor=admin,
        tenant_id=tenant.public_id,
        collector_id=collector.public_id,
        controller_id=controller.public_id,
    )
    assert (
        client.post(
            f"{root}/acknowledgment/", {"revision": new_revision.number}, format="json", **headers
        ).status_code
        == 204
    )
    delayed = {
        **batch,
        "batch_id": str(uuid4()),
        "observations": [{**observation, "observed_at": buffered_at.isoformat(), "value": 22}],
    }
    delayed_result = submit(delayed)
    assert delayed_result.status_code == 200
    assert delayed_result.json()["inserted"] == 1
    assert submit(delayed).json() == delayed_result.json()
    assert (
        submit(
            {
                **delayed,
                "batch_id": str(uuid4()),
                "observations": [{**observation, "observed_at": timezone.now().isoformat()}],
            }
        ).status_code
        == 409
    )
    unentitled = json.loads(payload)
    unentitled.update(sequence=2, features=[])
    denied_payload = json.dumps(unentitled, sort_keys=True, separators=(",", ":")).encode()
    import_license(
        denied_payload,
        vendor.sign(denied_payload),
        actor=admin,
        tenant_id=tenant.public_id,
        trusted_keys={"test": vendor.public_key()},
    )
    assert client.get(f"{root}/configuration/", **headers).status_code == 403
    restored = json.loads(payload)
    restored["sequence"] = 3
    restored["device_capacity"] = 2
    restored_payload = json.dumps(restored, sort_keys=True, separators=(",", ":")).encode()
    import_license(
        restored_payload,
        vendor.sign(restored_payload),
        actor=admin,
        tenant_id=tenant.public_id,
        trusted_keys={"test": vendor.public_key()},
    )

    client.force_authenticate(reader)
    relocated = Location.objects.create(site=site, code="NEW", name="New floor")
    OrganizationMembership.objects.create(
        user=reader, organization=org, role=role, location=relocated
    )
    device.location = relocated
    device.save()
    assert client.get(latest, **user_headers).json()["results"] == []
    client.force_authenticate(None)
    assert submit({**delayed, "batch_id": str(uuid4())}).status_code == 403
    client.force_authenticate(reader)
    with pytest.raises(ValueError, match="reviewed location transfer"):
        publish_controller(
            actor=admin,
            tenant_id=tenant.public_id,
            collector_id=collector.public_id,
            controller_id=controller.public_id,
        )
    configure_tenant(tenant.public_id, actor=admin, modules=["bms"], features=["bms.edge"])
    assert client.get(latest, **user_headers).status_code == 404
    client.force_authenticate(None)
    new_secret = change_credential(
        actor=admin, tenant_id=tenant.public_id, collector_id=collector.public_id
    )
    assert client.post(f"{root}/heartbeat/", **headers).status_code == 403
    headers["HTTP_AUTHORIZATION"] = f"Edge {new_secret}"
    assert client.post(f"{root}/heartbeat/", **headers).status_code == 204
    change_credential(
        actor=admin, tenant_id=tenant.public_id, collector_id=collector.public_id, revoke=True
    )
    assert client.get(f"{root}/configuration/", **headers).status_code == 403
    assert submit(delayed).status_code == 403

    # Recommission two controllers under one new credential; restore the first
    # device's originally pinned location before permitting its reassignment.
    device.location = floor
    device.save()
    gateway, token = register_collector(
        actor=admin,
        tenant_id=tenant.public_id,
        site_id=site.public_id,
        name="Multi-controller gateway",
    )
    second_device = type(device).objects.create(
        organization=org,
        site=site,
        location=floor,
        device_model=device.device_model,
        code="SECOND",
        name="Second",
    )
    second_manifest = json.loads(manifest.read_text())
    second_manifest["controller"].update(host="192.0.2.11", device_instance=51)
    manifest.write_text(json.dumps(second_manifest), encoding="utf-8")
    response = StringIO()
    call_command(
        "configure_bacnet", *args[:-1], str(second_device.public_id), "--apply", stdout=response
    )
    second_controller = BacnetController.objects.get(
        public_id=json.loads(response.getvalue())["controller"]
    )
    root_v2 = f"/api/v1/edge/v2/{gateway.public_id}"
    # Shared Redis admission is qualified separately; stand in a lease that stays held.
    held = SimpleNamespace(confirm=lambda: None)
    monkeypatch.setattr("apps.edge.admission.admit", lambda *_: nullcontext(held))
    machine = {"HTTP_AUTHORIZATION": f"Edge {token}", "secure": True}
    settings.EDGE_MULTI_CONTROLLER_ENABLED = False
    assert client.post(f"{root_v2}/batches/", {}, format="json", **machine).status_code == 404
    settings.EDGE_MULTI_CONTROLLER_ENABLED = True
    groups = []
    for source in (controller, second_controller):
        published = publish_controller(
            actor=admin,
            tenant_id=tenant.public_id,
            collector_id=gateway.public_id,
            controller_id=source.public_id,
            additive=True,
        )
        assignment_id = published.payload["assignment_id"]
        base = f"{root_v2}/assignments/{assignment_id}"
        config = client.get(f"{base}/configuration/", **machine).json()
        ack = {"revision": published.number, "checksum": config["checksum"]}
        assert (
            client.post(
                f"{base}/acknowledgment/", {**ack, "checksum": "0" * 64}, format="json", **machine
            ).status_code
            == 409
        )
        assert (
            client.post(f"{base}/acknowledgment/", ack, format="json", **machine).status_code == 204
        )
        groups.append(
            {
                "assignment_id": assignment_id,
                "revision": published.number,
                "observations": [
                    {
                        **observation,
                        "point_id": config["points"][0]["id"],
                        "observed_at": timezone.now().isoformat(),
                    }
                ],
            }
        )
    payload_v2 = {"batch_id": str(uuid4()), "groups": groups}
    assert (
        client.get(f"/api/v1/edge/v1/{gateway.public_id}/configuration/", **machine).status_code
        == 409
    )
    ordered = sorted(groups, key=lambda group: group["assignment_id"])
    invalid = [ordered[0], {**ordered[1], "revision": 9999}]
    assert (
        client.post(
            f"{root_v2}/batches/", {**payload_v2, "groups": invalid}, format="json", **machine
        ).status_code
        == 409
    )
    result = client.post(f"{root_v2}/batches/", payload_v2, format="json", **machine)
    assert result.status_code == 200 and result.json()["inserted"] == 2
    assert (
        client.post(
            f"{root_v2}/batches/", {**payload_v2, "groups": groups[:1]}, format="json", **machine
        ).status_code
        == 409
    )
    assert (
        client.post(f"{root_v2}/batches/", payload_v2, format="json", **machine).json()
        == result.json()
    )
    call_command(
        "configure_edge",
        *actor_args,
        "remove-assignment",
        "--collector",
        str(gateway.public_id),
        "--assignment",
        groups[0]["assignment_id"],
        stdout=StringIO(),
    )
    assert (
        client.post(
            f"{root_v2}/batches/",
            {**payload_v2, "batch_id": str(uuid4())},
            format="json",
            **machine,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"{root_v2}/batches/",
            {"batch_id": str(uuid4()), "groups": groups[1:]},
            format="json",
            **machine,
        ).json()["duplicates"]
        == 1
    )


def _check_workspace_and_report(
    client, settings, admin, reader, org, site, floor, device, point, user_headers, older
):
    from tempfile import TemporaryDirectory
    from unittest.mock import patch

    from apps.reports.models import ReportDefinition, ReportParameter, ReportRun
    from apps.reports.tasks import generate_report
    from apps.workspace.services import save_workspace

    nav = {
        "code": "monitoring",
        "label": "Monitoring",
        "icon": "chart",
        "route": "dashboard",
        "feature": "bms.telemetry",
        "permission": "telemetry.view_latestnumerictelemetry",
        "children": [],
        "order": 10,
    }
    widget = {
        "code": "temperature",
        "label": "Temperature",
        "kind": "numeric",
        "device": str(device.public_id),
        "metric": str(point.metric.public_id),
        "x": 0,
        "y": 0,
        "width": 3,
        "height": 2,
    }
    save_workspace(
        org.public_id,
        {
            "navigation": [nav],
            "dashboards": [{"code": "monitoring", "label": "Monitoring", "widgets": [widget]}],
        },
        actor=admin,
        publish=True,
    )
    scoped_headers = {
        **user_headers,
        "HTTP_X_SITE_ID": str(site.public_id),
        "HTTP_X_LOCATION_ID": str(floor.public_id),
    }
    hidden_location = Location.objects.create(site=site, code="PRIVATE", name="Private floor")
    options = client.get("/api/v1/workspace/options/", **user_headers).json()
    choices = {item["public_id"] for item in options["locations"]["results"]}
    assert str(floor.public_id) in choices
    assert str(hidden_location.public_id) not in choices
    assert options["sites"]["results"] == []
    assert client.get("/api/v1/workspace/navigation/", **user_headers).json() == {"items": []}
    assert (
        client.get("/api/v1/workspace/navigation/", **scoped_headers).json()["items"][0]["code"]
        == "monitoring"
    )
    dashboards = client.get("/api/v1/workspace/dashboards/", **scoped_headers).json()["dashboards"]
    assert dashboards[0]["widgets"][0]["code"] == "temperature"
    response = client.get(
        "/api/v1/workspace/dashboards/monitoring/widgets/temperature/", **scoped_headers
    )
    assert response.json()["results"][0]["value"] == 23.5
    assert (
        client.get(
            "/api/v1/workspace/dashboards/monitoring/widgets/unknown/", **scoped_headers
        ).status_code
        == 404
    )

    definition = ReportDefinition.objects.create(
        organization=org,
        code="HISTORY",
        name="Controller history",
        handler_key="bms.device_history.v1",
        allowed_formats=["CSV"],
    )
    for field, kind in (
        ("device", "STRING"),
        ("metric", "STRING"),
        ("start", "DATETIME"),
        ("end", "DATETIME"),
    ):
        ReportParameter.objects.create(
            definition=definition,
            key=field,
            label=field,
            data_type=kind,
            is_required=True,
        )
    request = {
        "definition_id": str(definition.public_id),
        "output_format": "CSV",
        "parameters": {
            "device": str(device.public_id),
            "metric": str(point.metric.public_id),
            "start": older.isoformat(),
            "end": (timezone.now() + timedelta(minutes=1)).isoformat(),
        },
    }
    settings.REPORT_API_ENABLED = True
    assert (
        client.post("/api/v1/reports/runs/", request, format="json", **user_headers).status_code
        == 403
    )
    reporter = User.objects.create_user(email="history-reporter@example.test")
    TenantMembership.objects.create(
        tenant=org.tenant, user=reporter, status=MembershipStatus.ACTIVE
    )
    report_role = Role.objects.create(organization=org, code="HISTORY", name="Report operator")
    report_role.permissions.set(
        Permission.objects.filter(
            codename__in=("add_reportrun", "view_reportartifact", "view_numerictelemetry")
        )
    )
    OrganizationMembership.objects.create(user=reporter, organization=org, role=report_role)
    client.force_authenticate(reporter)
    with TemporaryDirectory() as directory:
        settings.REPORT_STORAGE_ROOT = directory
        settings.OBJECT_STORAGE_BACKEND = "local"
        with patch("api.v1.reports.transaction.on_commit"):
            response = client.post("/api/v1/reports/runs/", request, format="json", **user_headers)
        assert response.status_code == 202
        run = ReportRun.objects.get(public_id=response.json()["id"])
        status_path = f"/api/v1/reports/runs/{run.public_id}/"
        progress = client.get(status_path, **user_headers)
        assert progress.status_code == 200
        assert progress.json()["run_state"] == "QUEUED"
        assert progress.json()["artifact_id"] is None
        assert generate_report(run.pk, str(org.tenant.public_id)) == str(run.public_id)
        run.refresh_from_db()
        assert run.status == "SUCCEEDED", run.error_message
        progress = client.get(status_path, **user_headers)
        assert progress.status_code == 200
        assert progress.json() == {
            "id": str(run.public_id),
            "run_state": "SUCCEEDED",
            "output_format": "CSV",
            "artifact_id": str(run.artifacts.get().public_id),
        }
        path = f"/api/v1/reports/artifacts/{progress.json()['artifact_id']}/"
        response = client.get(path, **user_headers)
        assert response.status_code == 200
        content = b"".join(response.streaming_content)
        # Django's test client closes an exhausted stream with request-finished
        # database cleanup disconnected. Closing it again breaks the test transaction.
        assert response.closed
        assert b"23.5" in content
        run.artifacts.update(expires_at=timezone.now())
        assert client.get(status_path, **user_headers).json()["artifact_id"] is None
        assert client.get(path, **user_headers).status_code == 404
        client.force_authenticate(reader)
        assert client.get(path, **user_headers).status_code == 403
        assert client.get(status_path, **user_headers).status_code == 403
        grant = OrganizationMembership.objects.create(
            user=reader, organization=org, role=report_role
        )
        assert client.get(status_path, **user_headers).status_code == 404
        grant.delete()
