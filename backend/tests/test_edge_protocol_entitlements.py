"""Protocol-specific edge entitlements and backend-published non-BACnet assignments."""

import base64
import json
from contextlib import nullcontext
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from apps.alerts.models import TrapEvent
from apps.capabilities.effective import EDGE_FEATURES, PROTOCOL_FEATURES
from apps.capabilities.services import configure_tenant, publish_catalog
from apps.configuration.models import CollectionProfile, CollectionProfileMetric
from apps.credentials.models import CredentialProfile
from apps.devices.models import DeviceEndpoint
from apps.edge.models import EdgeAssignment
from apps.edge.services import (
    change_credential,
    protocol_allowed,
    publish_endpoint,
    register_collector,
    remove_assignment,
)
from apps.licensing.models import Installation
from apps.licensing.services import import_license
from apps.metrics.models import ModbusMetricMapping, MqttMetricMapping, SnmpMetricMapping
from apps.protocols.models import ProtocolCapability
from apps.telemetry.models import NumericTelemetry
from apps.users.models import User
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.utils import timezone
from rest_framework.test import APIClient

from .test_protocol_extensions import commissioning_station as commissioning_station
from .test_worker_tenant_scope import resources as resources

pytestmark = [pytest.mark.postgres, pytest.mark.django_db]

CATALOG = {
    "modules": [{"code": "bms", "label": "Monitoring"}, {"code": "edge", "label": "Edge"}],
    "features": [
        {"code": "bms.edge", "label": "BACnet collection", "module": "bms"},
        *(
            {"code": code, "label": code, "module": "edge"}
            for code in ("edge.modbus", "edge.snmp", "edge.snmp.events", "edge.mqtt")
        ),
    ],
}


class Vendor:
    """Synthetic vendor: a disposable Ed25519 key that signs successive tenant licenses."""

    def __init__(self, settings, tenant, admin):
        self.key = Ed25519PrivateKey.generate()
        self.tenant, self.admin = tenant, admin
        self.installation = Installation.objects.create()
        self.sequence = 0
        settings.LICENSE_VERIFICATION_KEYS = json.dumps(
            {"test": base64.b64encode(self.key.public_key().public_bytes_raw()).decode()}
        )

    def issue(self, features, *, devices=5, collectors=2):
        self.sequence += 1
        now = int(timezone.now().timestamp())
        payload = json.dumps(
            {
                "version": 1,
                "algorithm": "Ed25519",
                "key_id": "test",
                "license_id": str(uuid4()),
                "installation_id": str(self.installation.public_id),
                "tenant_id": str(self.tenant.public_id),
                "sequence": self.sequence,
                "issued_at": now - 60,
                "not_before": now - 60,
                "expires_at": now + 3600,
                "modules": ["bms", "edge"],
                "features": sorted(features),
                "device_capacity": devices,
                "collector_capacity": collectors,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        import_license(
            payload,
            self.key.sign(payload),
            actor=self.admin,
            tenant_id=self.tenant.public_id,
            trusted_keys={"test": self.key.public_key()},
        )


@pytest.fixture
def station(commissioning_station, settings, monkeypatch):
    tenant, foreign, measurement, new_device, execute = commissioning_station
    settings.EDGE_API_ENABLED = True
    settings.EDGE_MULTI_CONTROLLER_ENABLED = True
    settings.EDGE_PROTOCOL_ASSIGNMENTS_ENABLED = True
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    # Shared Redis admission is qualified separately (Track E); stand in a held lease.
    held = SimpleNamespace(confirm=lambda: None)
    monkeypatch.setattr("apps.edge.admission.admit", lambda *_: nullcontext(held))
    admin = User.objects.create_superuser(email="edge-platform@example.test")
    publish_catalog(CATALOG, actor=admin)
    # The tenant selects every edge protocol; only the license decides what is granted.
    configure_tenant(
        tenant.public_id, actor=admin, modules=["bms", "edge"], features=sorted(EDGE_FEATURES)
    )
    vendor = Vendor(settings, tenant, admin)
    site = new_device("SITE-PROBE").site

    def modbus(code):
        device = new_device(code)
        ProtocolCapability.objects.get_or_create(
            device_model=device.device_model, protocol="MODBUS_TCP"
        )
        profile = CollectionProfile.objects.create(code=f"p-{code}", name=code)
        CollectionProfileMetric.objects.create(profile=profile, device_model_metric=measurement)
        register = ModbusMetricMapping.objects.get_or_create(
            device_model_metric=measurement,
            address=20,
            data_type="UINT16",
            register_count=1,
            defaults={"scale": Decimal("0.1")},
        )[0]
        manifest = {
            "protocol": "MODBUS_TCP",
            "address": "modbus-sim.example",
            "port": 1502,
            "credential": None,
            "profile": str(profile.public_id),
            "mappings": [str(register.public_id)],
            "options": {"unit_id": 1, "timeout_seconds": 3, "max_registers_per_request": 125},
        }
        execute(device, manifest, "stage")
        execute(device, manifest, "publish")
        return device.endpoints.get()

    def mqtt(code):
        device = new_device(code)
        ProtocolCapability.objects.get_or_create(
            device_model=device.device_model,
            protocol="MQTT",
            defaults={"can_poll": False, "can_subscribe": True},
        )
        MqttMetricMapping.objects.get_or_create(
            device_model_metric=measurement, topic_filter="meter/voltage", value_path="voltage"
        )
        mapping = MqttMetricMapping.objects.get(device_model_metric=measurement)
        manifest = {
            "protocol": "MQTT",
            "address": "broker.example",
            "port": 8883,
            "credential": None,
            "profile": None,
            "mappings": [str(mapping.public_id)],
            "options": {"tls_enabled": True, "clean_session": False, "keepalive_seconds": 30},
        }
        execute(device, manifest, "stage")
        execute(device, manifest, "publish")
        return device.endpoints.get()

    def trap(code):
        device = new_device(code)
        ProtocolCapability.objects.get_or_create(
            device_model=device.device_model,
            protocol="SNMP_TRAP",
            defaults={"can_poll": False, "can_receive_events": True},
        )
        credential = CredentialProfile.objects.create(
            organization=device.organization,
            name=f"Receiver {code}",
            credential_type="SNMP_V3",
            key_id="fixture",
            encrypted_secret=b"opaque-test-fixture",
        )
        mapping = SnmpMetricMapping.objects.get_or_create(
            device_model_metric=measurement,
            oid="1.3.6.1.4.1.20.4",
            defaults={"scale": Decimal("0.1")},
        )[0]
        manifest = {
            "protocol": "SNMP_TRAP",
            "address": "192.0.2.9",
            "port": 162,
            "credential": str(credential.public_id),
            "profile": None,
            "mappings": [str(mapping.public_id)],
            "options": {
                "version": "3",
                "receiver": "edge_receiver",
                "notifications": [
                    {
                        "enterprise_oid": "1.3.6.1.4.1.20",
                        "notification_oid": "1.3.6.1.4.1.20.1",
                        "mappings": [str(mapping.public_id)],
                    }
                ],
            },
        }
        execute(device, manifest, "stage")
        execute(device, manifest, "publish")
        return device.endpoints.get()

    return SimpleNamespace(
        trap=trap,
        tenant=tenant,
        foreign=foreign,
        admin=admin,
        vendor=vendor,
        site=site,
        modbus=modbus,
        mqtt=mqtt,
        client=APIClient(),
    )


def _register(s, name="Gateway"):
    return register_collector(
        actor=s.admin, tenant_id=s.tenant.public_id, site_id=s.site.public_id, name=name
    )


def _publish(s, collector, endpoint):
    return publish_endpoint(
        actor=s.admin,
        tenant_id=s.tenant.public_id,
        collector_id=collector.public_id,
        endpoint_id=endpoint.public_id,
    )


def _machine(token):
    return {"HTTP_AUTHORIZATION": f"Edge {token}", "secure": True}


def _accept(s, collector, token, revision):
    """Fetch, verify and acknowledge an assignment exactly as the collector does."""
    base = f"/api/v1/edge/v2/{collector.public_id}/assignments/{revision.payload['assignment_id']}"
    response = s.client.get(f"{base}/protocol-configuration/", **_machine(token))
    assert response.status_code == 200, response.content
    config = response.json()
    ack = {"revision": revision.number, "checksum": config["checksum"]}
    response = s.client.post(f"{base}/acknowledgment/", ack, format="json", **_machine(token))
    assert response.status_code == 204, response.content
    return config


def _submit(s, collector, token, revision, value):
    group = {
        "assignment_id": revision.payload["assignment_id"],
        "revision": revision.number,
        "observations": [
            {
                "point_id": revision.payload["points"][0]["id"],
                "observed_at": timezone.now().isoformat(),
                "quality": "GOOD",
                "value": value,
            }
        ],
    }
    return s.client.post(
        f"/api/v1/edge/v2/{collector.public_id}/batches/",
        {"batch_id": str(uuid4()), "groups": [group]},
        format="json",
        **_machine(token),
    )


def test_protocol_features_are_distinct_catalog_codes():
    assert PROTOCOL_FEATURES["BACNET_IP"] == "bms.edge"
    assert {PROTOCOL_FEATURES[p] for p in ("MODBUS_TCP", "MODBUS_RTU", "MODBUS_RTU_TCP")} == {
        "edge.modbus"
    }
    assert PROTOCOL_FEATURES["SNMP"] != PROTOCOL_FEATURES["SNMP_TRAP"]
    assert len(EDGE_FEATURES) == 5


def test_licensed_modbus_flows_from_publication_to_durable_ingestion(station, settings):
    s = station
    s.vendor.issue({"edge.modbus"})
    collector, token = _register(s)
    endpoint = s.modbus("MB-1")
    assert not endpoint.is_active
    revision = _publish(s, collector, endpoint)
    endpoint.refresh_from_db()
    assert endpoint.is_active
    payload = revision.payload
    assert (payload["protocol"], payload["credential_ref"], payload["read_only"]) == (
        "MODBUS_TCP",
        None,
        True,
    )
    assert payload["points"][0]["address"] == 20 and payload["points"][0]["kind"] == "NUMERIC"
    assert payload["commissioning_revision"] == 1

    base = f"/api/v1/edge/v2/{collector.public_id}/assignments/{payload['assignment_id']}"
    # The frozen BACnet route refuses non-BACnet payloads rather than misdescribing them.
    assert s.client.get(f"{base}/configuration/", **_machine(token)).status_code == 409
    config = _accept(s, collector, token, revision)
    assert config["options"]["unit_id"] == 1

    response = _submit(s, collector, token, revision, 2300)
    assert response.status_code == 200, response.content
    assert response.json()["inserted"] == 1
    stored = NumericTelemetry.objects.get(device=endpoint.device)
    assert stored.value == pytest.approx(230.0)
    assert stored.source_protocol == "MODBUS_TCP"

    settings.EDGE_PROTOCOL_ASSIGNMENTS_ENABLED = False
    assert s.client.get(f"{base}/protocol-configuration/", **_machine(token)).status_code == 404


def test_unlicensed_protocols_are_refused_at_every_stage(station):
    s = station
    s.vendor.issue({"edge.modbus"})
    collector, _ = _register(s)
    with pytest.raises(PermissionDenied, match="Protocol entitlement"):
        _publish(s, collector, s.mqtt("MQ-1"))
    for protocol in ("BACNET_IP", "SNMP", "SNMP_TRAP", "MQTT"):
        with pytest.raises(PermissionDenied):
            protocol_allowed(s.tenant, protocol)
    protocol_allowed(s.tenant, "MODBUS_RTU")
    assert not EdgeAssignment.objects.filter(endpoint__protocol="MQTT").exists()


def test_collectors_need_an_edge_protocol_feature(station):
    s = station
    s.vendor.issue(set())
    with pytest.raises(PermissionDenied, match="Collector entitlement"):
        _register(s)
    s.vendor.issue({"edge.mqtt"})
    assert _register(s)[0].is_active


def test_mixed_assignments_and_entitlement_removal_are_independent(station):
    s = station
    s.vendor.issue({"edge.modbus", "edge.mqtt"})
    collector, token = _register(s)
    meter = _publish(s, collector, s.modbus("MB-1"))
    broker = _publish(s, collector, s.mqtt("MQ-1"))
    _accept(s, collector, token, meter)
    _accept(s, collector, token, broker)
    assert _submit(s, collector, token, broker, 231.5).status_code == 200

    s.vendor.issue({"edge.modbus"})
    base = f"/api/v1/edge/v2/{collector.public_id}/assignments"
    refused = s.client.get(
        f"{base}/{broker.payload['assignment_id']}/protocol-configuration/", **_machine(token)
    )
    assert refused.status_code == 403
    assert _submit(s, collector, token, broker, 232.0).status_code == 403
    # The licensed protocol keeps collecting on the same collector.
    assert _submit(s, collector, token, meter, 2310).status_code == 200
    assert NumericTelemetry.objects.filter(source_protocol="MQTT").count() == 1


def test_device_capacity_counts_every_protocol(station):
    s = station
    s.vendor.issue({"edge.modbus", "edge.mqtt"}, devices=1)
    collector, _ = _register(s)
    _publish(s, collector, s.modbus("MB-1"))
    with pytest.raises(PermissionDenied, match="Device capacity"):
        _publish(s, collector, s.mqtt("MQ-1"))
    # Republishing an already allocated endpoint is not a new allocation.
    endpoint = DeviceEndpoint.objects.get(device__code="MB-1")
    assert _publish(s, collector, endpoint).payload["protocol"] == "MODBUS_TCP"


def test_cross_tenant_and_foreign_collector_requests_are_refused(station):
    s = station
    s.vendor.issue({"edge.modbus"})
    collector, token = _register(s, "First")
    second, second_token = _register(s, "Second")
    endpoint = s.modbus("MB-1")
    revision = _publish(s, collector, endpoint)
    # Another tenant cannot address this tenant's collector or endpoint at all.
    with pytest.raises(ObjectDoesNotExist):
        publish_endpoint(
            actor=s.admin,
            tenant_id=s.foreign.public_id,
            collector_id=collector.public_id,
            endpoint_id=endpoint.public_id,
        )
    with pytest.raises(ValueError, match="already has an active collector"):
        _publish(s, second, endpoint)
    url = (
        f"/api/v1/edge/v2/{second.public_id}/assignments/"
        f"{revision.payload['assignment_id']}/protocol-configuration/"
    )
    assert s.client.get(url, **_machine(second_token)).status_code == 409
    assert s.client.get(url, **_machine(token)).status_code == 403
    operator = User.objects.create_user(email="not-platform@example.test")
    with pytest.raises(PermissionDenied):
        publish_endpoint(
            actor=operator,
            tenant_id=s.tenant.public_id,
            collector_id=collector.public_id,
            endpoint_id=endpoint.public_id,
        )


def test_removal_and_revocation_stop_endpoint_ingestion(station):
    s = station
    s.vendor.issue({"edge.modbus"})
    collector, token = _register(s)
    first = _publish(s, collector, s.modbus("MB-1"))
    second = _publish(s, collector, s.modbus("MB-2"))
    _accept(s, collector, token, first)
    _accept(s, collector, token, second)
    remove_assignment(
        actor=s.admin,
        tenant_id=s.tenant.public_id,
        collector_id=collector.public_id,
        assignment_id=first.payload["assignment_id"],
    )
    assert not DeviceEndpoint.objects.get(device__code="MB-1").is_active
    assert _submit(s, collector, token, first, 2300).status_code == 403
    assert _submit(s, collector, token, second, 2300).status_code == 200
    change_credential(
        actor=s.admin, tenant_id=s.tenant.public_id, collector_id=collector.public_id, revoke=True
    )
    assert not DeviceEndpoint.objects.get(device__code="MB-2").is_active
    assert _submit(s, collector, token, second, 2300).status_code == 403


def test_publication_requires_reviewed_commissioning_and_no_other_owner(station):
    s = station
    s.vendor.issue({"edge.modbus"})
    collector, _ = _register(s)
    endpoint = s.modbus("MB-1")
    endpoint.device.collection_assignment.is_active = True
    endpoint.device.collection_assignment.save(update_fields=["is_active"])
    with pytest.raises(ValueError, match="reviewed cutover"):
        _publish(s, collector, endpoint)
    endpoint.device.collection_assignment.is_active = False
    endpoint.device.collection_assignment.save(update_fields=["is_active"])
    endpoint.device.configuration_revisions.all().delete()
    with pytest.raises(ValueError, match="commissioning manifest"):
        _publish(s, collector, endpoint)


def _events(s, collector, token, revision, *, event_id=None, number=None):
    url = (
        f"/api/v1/edge/v2/{collector.public_id}/assignments/"
        f"{revision.payload['assignment_id']}/events/"
    )
    body = {
        "revision": number or revision.number,
        "events": [
            {
                "event_id": str(event_id or uuid4()),
                "source_ip": "192.0.2.9",
                "source_port": 60162,
                "enterprise_oid": "1.3.6.1.4.1.20",
                "notification_oid": "1.3.6.1.4.1.20.1",
                "varbinds": {"1.3.6.1.4.1.20.4": 250},
            }
        ],
    }
    return s.client.post(url, body, format="json", **_machine(token))


def test_snmp_events_need_their_own_entitlement_and_route_once(station):
    s = station
    s.vendor.issue({"edge.snmp"})
    collector, token = _register(s)
    endpoint = s.trap("TRAP-1")
    with pytest.raises(PermissionDenied, match="Protocol entitlement"):
        _publish(s, collector, endpoint)
    s.vendor.issue({"edge.snmp.events"})
    revision = _publish(s, collector, endpoint)
    assert revision.payload["credential_ref"] is not None
    assert revision.payload["options"]["receiver"] == "edge_receiver"
    # Events are refused until the collector acknowledges the published revision.
    assert _events(s, collector, token, revision).status_code == 409
    _accept(s, collector, token, revision)
    event_id = uuid4()
    first = _events(s, collector, token, revision, event_id=event_id)
    assert first.status_code == 200, first.content
    assert _events(s, collector, token, revision, event_id=event_id).json() == first.json()
    stored = TrapEvent.objects.get()
    assert Decimal(stored.varbinds[0]["value"]) == 25
    assert stored.source_endpoint_id == endpoint.public_id
    assert _events(s, collector, token, revision, number=revision.number + 5).status_code == 409
    url = f"/api/v1/edge/v2/{collector.public_id}/assignments/{revision.payload['assignment_id']}"
    assert s.client.get(f"{url}/events/", **_machine(token)).status_code == 405

    s.vendor.issue({"edge.snmp"})
    assert _events(s, collector, token, revision).status_code == 403
    assert TrapEvent.objects.count() == 1


def test_events_are_refused_for_polling_assignments(station):
    s = station
    s.vendor.issue({"edge.modbus"})
    collector, token = _register(s)
    revision = _publish(s, collector, s.modbus("MB-1"))
    _accept(s, collector, token, revision)
    assert _events(s, collector, token, revision).status_code == 409
