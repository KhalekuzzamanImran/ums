"""Configured electrical topology per site (UI-13): validation, authorization and states."""

from datetime import timedelta

import pytest
from apps.audit.models import AuditEvent
from apps.configuration.models import ElectricalConnection, ElectricalNode
from apps.devices.models import Device
from apps.metrics.models import DeviceModelMetric
from apps.organizations.models import OrganizationMembership, Site
from apps.telemetry.models import LatestNumericTelemetry, LatestStateTelemetry
from apps.users.models import User
from django.contrib.auth.models import Permission
from django.utils import timezone
from rest_framework.test import APIClient

from .test_worker_tenant_scope import resources as resources
from .test_workspace_templates import _customer

TOPOLOGY = "/api/v1/electrical/topology/"


@pytest.fixture
def plant(resources, settings, monkeypatch):
    data = _customer(resources, settings, monkeypatch)
    settings.ELECTRICAL_TOPOLOGY_API_ENABLED = True
    primary = data["devices"]["ELECTRICITY"]
    data["primary"] = primary
    data["power"] = data["metrics"]["energy"]
    data["state"] = DeviceModelMetric.objects.get(
        device_model=primary.device_model, metric__code="run_state"
    )
    return data


def _client(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def _headers(plant, site=None):
    return {
        "HTTP_X_TENANT_ID": str(plant["tenant"].public_id),
        "HTTP_X_ORGANIZATION_ID": str(plant["org"].public_id),
        "HTTP_X_SITE_ID": str((site or plant["site"]).public_id),
    }


def _document(plant, **main):
    return {
        "nodes": [
            {"code": "grid", "name": "Utility supply", "kind": "GRID", "order": 1},
            {"code": "gen", "name": "Standby generator", "kind": "GENERATOR", "order": 2},
            {
                "code": "main",
                "name": "Main switchboard",
                "kind": "MAIN_DISTRIBUTION",
                "device": str(plant["primary"].public_id),
                "power_metric": str(plant["power"].public_id),
                "state_metric": str(plant["state"].public_id),
                "energized_values": ["on"],
                "de_energized_values": ["off"],
                **main,
            },
            {"code": "f1", "name": "Feeder 1", "kind": "FEEDER"},
            {"code": "hall", "name": "Production hall", "kind": "BUILDING"},
        ],
        "connections": [
            {"upstream": "grid", "downstream": "main"},
            {"upstream": "gen", "downstream": "main"},
            {"upstream": "main", "downstream": "f1"},
            {"upstream": "f1", "downstream": "hall"},
        ],
    }


def _latest(plant, *, power=412.5, state="on", quality="GOOD", site=None):
    primary, org = plant["primary"], plant["org"]
    ownership = {
        "observed_tenant_id": plant["tenant"].public_id,
        "observed_organization_id": org.public_id,
        "observed_site_id": (site or primary.site).public_id,
        "observed_location_id": primary.location.public_id if primary.location_id else None,
        "observed_at": timezone.now() - timedelta(minutes=1),
        "quality": quality,
        "source_protocol": "BACNET_IP",
    }
    LatestNumericTelemetry.objects.update_or_create(
        device=primary, device_model_metric=plant["power"], defaults={**ownership, "value": power}
    )
    LatestStateTelemetry.objects.update_or_create(
        device=primary, device_model_metric=plant["state"], defaults={**ownership, "value": state}
    )


def _grant(plant, *codenames):
    for codename in codenames:
        plant["role"].permissions.add(Permission.objects.get(codename=codename))


def _nodes(response):
    assert response.status_code == 200, response.content
    return {node["code"]: node for node in response.json()["nodes"]}


@pytest.mark.django_db
def test_configured_topology_reports_configured_states_and_readings_only(plant):
    admin, reader = plant["admin"], plant["reader"]
    applied = _client(admin).put(TOPOLOGY, _document(plant), format="json", **_headers(plant))
    assert applied.status_code == 200, applied.content
    assert applied.json() == {"nodes": 5, "connections": 4}
    assert AuditEvent.objects.filter(action="ELECTRICAL_TOPOLOGY").count() == 1
    _latest(plant)
    client = _client(reader)

    # The structure needs its own view grant; resource and telemetry grants are not enough.
    assert client.get(TOPOLOGY, **_headers(plant)).status_code == 403
    _grant(plant, "view_electricalnode")
    body = client.get(TOPOLOGY, **_headers(plant))
    nodes = _nodes(body)
    assert body.json()["configured"] is True
    main = nodes["main"]
    assert main["reading"]["status"] == "OK" and main["reading"]["value"] == 412.5
    assert main["reading"]["unit"] == "kWh"
    # Latest state is not granted: unknown, explicitly, never guessed from the power value.
    assert (main["state"], main["state_status"]) == ("unknown", "NOT_AUTHORIZED")
    # Nodes without measurements are unknown, not energized because a neighbour is.
    assert {nodes[code]["state_status"] for code in ("grid", "gen", "f1", "hall")} == {
        "NOT_CONFIGURED"
    }
    assert {nodes[code]["state"] for code in ("grid", "gen", "f1", "hall")} == {"unknown"}
    ids = {node["id"]: code for code, node in nodes.items()}
    pairs = {(ids[c["upstream"]], ids[c["downstream"]]) for c in body.json()["connections"]}
    assert pairs == {("grid", "main"), ("gen", "main"), ("main", "f1"), ("f1", "hall")}

    _grant(plant, "view_lateststatetelemetry")
    assert (_nodes(client.get(TOPOLOGY, **_headers(plant)))["main"]["state"]) == "energized"
    _latest(plant, state="off")
    assert _nodes(client.get(TOPOLOGY, **_headers(plant)))["main"]["state"] == "de_energized"
    _latest(plant, state="tripped")
    main = _nodes(client.get(TOPOLOGY, **_headers(plant)))["main"]
    assert (main["state"], main["state_status"]) == ("unknown", "UNMAPPED_VALUE")
    # A non-GOOD value is withheld rather than shown as a number.
    _latest(plant, quality="BAD")
    main = _nodes(client.get(TOPOLOGY, **_headers(plant)))["main"]
    assert main["reading"] == {
        **main["reading"],
        "value": None,
        "status": "NOT_GOOD_QUALITY",
    }
    assert main["state"] == "unknown"
    # Observations recorded for another site are not this device's readings.
    other = Site.objects.create(
        organization=plant["org"], concern=plant["site"].concern, code="O", name="Other"
    )
    _latest(plant, site=other)
    assert _nodes(client.get(TOPOLOGY, **_headers(plant)))["main"]["reading"]["status"] == "NO_DATA"


@pytest.mark.django_db
def test_topology_scope_membership_and_switch(plant, settings):
    _client(plant["admin"]).put(TOPOLOGY, _document(plant), format="json", **_headers(plant))
    _grant(plant, "view_electricalnode")
    org, site = plant["org"], plant["site"]
    remote = Site.objects.create(organization=org, concern=site.concern, code="R", name="Remote")
    narrow = User.objects.create_user(email="remote-only@example.test")
    narrow.tenant_memberships.create(tenant=plant["tenant"], status="ACTIVE")
    OrganizationMembership.objects.create(
        user=narrow, organization=org, role=plant["role"], site=remote
    )
    assert _client(narrow).get(TOPOLOGY, **_headers(plant)).status_code == 403
    remote_body = _client(narrow).get(TOPOLOGY, **_headers(plant, remote))
    assert remote_body.status_code == 200 and remote_body.json()["configured"] is False
    outsider = User.objects.create_user(email="topology-outsider@example.test")
    assert _client(outsider).get(TOPOLOGY, **_headers(plant)).status_code == 403
    headers = _headers(plant)
    headers.pop("HTTP_X_SITE_ID")
    assert _client(plant["reader"]).get(TOPOLOGY, **headers).status_code == 400
    # Only platform administrators configure topology.
    denied = _client(plant["reader"]).put(
        TOPOLOGY, _document(plant), format="json", **_headers(plant)
    )
    assert denied.status_code == 403
    settings.ELECTRICAL_TOPOLOGY_API_ENABLED = False
    assert _client(plant["reader"]).get(TOPOLOGY, **_headers(plant)).status_code == 404


@pytest.mark.django_db
def test_topology_validation_refuses_inconsistent_documents(plant):
    client, headers = _client(plant["admin"]), _headers(plant)
    foreign_site = Site.objects.create(
        organization=plant["org"], concern=plant["site"].concern, code="F", name="Foreign"
    )
    foreign = Device.objects.create(
        organization=plant["org"],
        site=foreign_site,
        device_model=plant["primary"].device_model,
        code="FOREIGN",
        name="Foreign",
    )
    cases = []
    cycle = _document(plant)
    cycle["connections"].append({"upstream": "hall", "downstream": "f1"})
    cases.append((cycle, "cycle"))
    into_source = _document(plant)
    into_source["connections"].append({"upstream": "main", "downstream": "gen"})
    cases.append((into_source, "source has no upstream"))
    cases.append((_document(plant, device=str(foreign.public_id)), "device of the site"))
    cases.append((_document(plant, power_metric=str(plant["state"].public_id)), "NUMERIC"))
    cases.append((_document(plant, energized_values=[]), "energized values"))
    cases.append((_document(plant, de_energized_values=["on"]), "both energized"))
    cases.append((_document(plant, kind="REACTOR"), "unsupported kind"))
    cases.append((_document(plant, script="rm -rf /"), "only declared fields"))
    dangling = _document(plant)
    dangling["connections"].append({"upstream": "main", "downstream": "nowhere"})
    cases.append((dangling, "undeclared node"))
    for document, message in cases:
        response = client.put(TOPOLOGY, document, format="json", **headers)
        assert response.status_code == 400, (message, response.content)
        assert message in str(response.json()), (message, response.json())
    assert not ElectricalNode.objects.exists()


@pytest.mark.django_db
def test_reconfiguration_deactivates_removed_elements_without_deleting(plant):
    client, headers = _client(plant["admin"]), _headers(plant)
    client.put(TOPOLOGY, _document(plant), format="json", **headers)
    smaller = _document(plant)
    smaller["nodes"] = [node for node in smaller["nodes"] if node["code"] != "hall"]
    smaller["connections"] = [c for c in smaller["connections"] if c["downstream"] != "hall"]
    response = client.put(TOPOLOGY, smaller, format="json", **headers)
    assert response.json() == {"nodes": 4, "connections": 3}
    hall = ElectricalNode.objects.get(code="hall")
    assert hall.is_active is False
    assert ElectricalConnection.objects.filter(downstream=hall, is_active=False).count() == 1
    _grant(plant, "view_electricalnode")
    nodes = _nodes(_client(plant["reader"]).get(TOPOLOGY, **headers))
    assert "hall" not in nodes
    # Restoring the element reactivates the same rows.
    client.put(TOPOLOGY, _document(plant), format="json", **headers)
    assert ElectricalNode.objects.filter(code="hall").count() == 1
    assert ElectricalConnection.objects.filter(downstream__code="hall", is_active=True).count() == 1
