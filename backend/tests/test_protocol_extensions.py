import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from apps.alerts.models import (
    AlertInstance,
    AlertRule,
    MaintenanceScope,
    MaintenanceWindow,
    TrapEvent,
)
from apps.capabilities.effective import EffectiveCapabilities
from apps.catalog.models import Unit
from apps.configuration.models import CollectionProfile, CollectionProfileMetric
from apps.credentials.models import CredentialProfile
from apps.devices.models import Device, DeviceEndpoint, Gateway
from apps.devices.protocol_setup import configure_protocol, parse_protocol_setup
from apps.metrics.models import (
    DeviceModelMetric,
    Metric,
    ModbusMetricMapping,
    MqttMetricMapping,
    SnmpMetricMapping,
)
from apps.protocols.models import ProtocolCapability
from apps.tenancy.worker_scope import WorkerScopeError
from apps.users.models import User
from collectors.common.base import CollectorDecodeError
from collectors.mqtt.consumer import MqttMessageProcessor
from collectors.trap_receiver.commissioned import process_authenticated_trap
from django.core.exceptions import ValidationError
from django.db import connections

from .test_worker_tenant_scope import resources as resources


def test_serial_manifest_rejects_network_ports_paths_and_invalid_parity():
    manifest = {
        "protocol": "MODBUS_RTU",
        "address": "meter_bus",
        "port": None,
        "gateway": str(uuid4()),
        "profile": str(uuid4()),
        "credential": None,
        "mappings": [str(uuid4())],
        "options": {
            "unit_id": 1,
            "baud_rate": 9600,
            "parity": "even",
            "stop_bits": 1,
            "timeout_seconds": 3,
            "max_registers_per_request": 125,
        },
    }
    assert parse_protocol_setup(manifest)[2] is None
    for changes in ({"address": "/dev/meter"}, {"port": 502}, {"gateway": None}):
        with pytest.raises(ValidationError):
            parse_protocol_setup({**manifest, **changes})
    with pytest.raises(ValidationError, match="parity"):
        parse_protocol_setup({**manifest, "options": {**manifest["options"], "parity": "none"}})


@pytest.fixture
def commissioning_station(resources):
    (tenant, foreign), (base, _) = resources
    template = base.device
    actor = User.objects.create_superuser(email="field-commissioning@example.test")
    unit = Unit.objects.create(code="v", name="Volt", symbol="V")
    measurement = DeviceModelMetric.objects.create(
        device_model=template.device_model,
        metric=Metric.objects.create(
            code="feed-voltage",
            name="Feed voltage",
            semantic="GAUGE",
            value_type="NUMERIC",
            canonical_unit=unit,
        ),
    )

    def new_device(code):
        return Device.objects.create(
            code=code,
            name=code,
            organization=template.organization,
            site=template.site,
            device_model=template.device_model,
        )

    def execute(device, manifest, action="preview"):
        return configure_protocol(
            actor=actor,
            tenant_id=tenant.public_id,
            device_id=device.public_id,
            document=manifest,
            action=action,
        )

    return tenant, foreign, measurement, new_device, execute


@pytest.mark.postgres
@pytest.mark.django_db
@pytest.mark.parametrize("protocol", ["MODBUS_RTU", "MODBUS_RTU_TCP"])
def test_rtu_bus_uses_one_gateway_and_rejects_duplicate_units(commissioning_station, protocol):
    _, _, measurement, new_device, execute = commissioning_station
    first = new_device("RTU-1")
    second = new_device("RTU-2")
    ProtocolCapability.objects.create(device_model=first.device_model, protocol=protocol)
    gateway = Gateway.objects.create(
        code="BUS", name="Bus", organization=first.organization, site=first.site, max_concurrency=2
    )
    profile = CollectionProfile.objects.create(code="rtu", name="RTU")
    CollectionProfileMetric.objects.create(profile=profile, device_model_metric=measurement)
    register = ModbusMetricMapping.objects.create(
        device_model_metric=measurement,
        address=20,
        data_type="UINT16",
        register_count=1,
        scale=Decimal("0.1"),
    )
    local = protocol == "MODBUS_RTU"
    options = {"unit_id": 17, "timeout_seconds": 3, "max_registers_per_request": 125}
    if local:
        options.update(baud_rate=19200, parity="none", stop_bits=2)
    manifest = {
        "protocol": protocol,
        "address": "serial_bus" if local else "Gateway.EXAMPLE",
        "port": None if local else 1502,
        "credential": None,
        "gateway": str(gateway.public_id),
        "profile": str(profile.public_id),
        "mappings": [str(register.public_id)],
        "options": options,
    }
    with pytest.raises(ValidationError, match="one outstanding"):
        execute(first, manifest, "stage")
    gateway.max_concurrency = 1
    gateway.save(update_fields=["max_concurrency"])
    execute(first, manifest, "stage")
    assert execute(first, manifest, "publish")["revision"] == 1
    endpoint = first.endpoints.get()
    snapshot = first.configuration_revisions.get().snapshot
    assert endpoint.port == (0 if local else 1502)
    assert snapshot["port"] == manifest["port"]
    assert snapshot["framing"] == "rtu_crc16"
    assert snapshot["scope"]["device"] == str(first.public_id)
    assert snapshot["mappings"][0]["scale"] == "0.100000000000"
    assert not endpoint.is_active and not first.collection_assignment.is_active
    with pytest.raises(ValidationError, match="already assigned"):
        execute(second, manifest, "stage")
    assert not second.endpoints.exists()
    execute(second, {**manifest, "options": {**options, "unit_id": 18}}, "stage")
    assert not second.endpoints.get().is_active


@pytest.mark.postgres
@pytest.mark.django_db
def test_mqtt_pins_subscription_and_preserves_event_identity(commissioning_station, monkeypatch):
    tenant, foreign, measurement, new_device, execute = commissioning_station
    device = new_device("MQTT-1")
    ProtocolCapability.objects.create(
        device_model=device.device_model, protocol="MQTT", can_poll=False, can_subscribe=True
    )
    mapping = MqttMetricMapping.objects.create(
        device_model_metric=measurement,
        topic_filter="meter/voltage",
        value_path="voltage",
        timestamp_path="sample.at",
        quality_path="sample.quality",
    )
    manifest = {
        "protocol": "MQTT",
        "address": "broker.example",
        "port": 8883,
        "credential": None,
        "profile": None,
        "mappings": [str(mapping.public_id)],
        "options": {
            "tls_enabled": True,
            "clean_session": False,
            "keepalive_seconds": 30,
            "delivery": {
                "qos": 1,
                "allow_retained": False,
                "reconnect_min_seconds": 2,
                "reconnect_max_seconds": 90,
            },
        },
    }
    execute(device, manifest, "stage")
    execute(device, manifest, "publish")
    endpoint = device.endpoints.get()
    published = device.configuration_revisions.get()
    assert not endpoint.is_active
    # Activate only the synthetic endpoint to exercise the trusted broker callback.
    device.endpoints.update(is_active=True)
    observed = datetime(2024, 4, 5, 7, 0, tzinfo=UTC)
    parsed = {"voltage": 19.5, "sample": {"at": "2024-04-05T13:00:00+06:00", "quality": "GOOD"}}
    packet = json.dumps(parsed).encode()
    calls = []

    def fake_ingest(envelopes, **context):
        calls.extend(envelopes)
        assert context["tenant_id"] == tenant.public_id

    monkeypatch.setattr("collectors.mqtt.consumer.TelemetryIngestionService.ingest", fake_ingest)
    args = {
        "endpoint_id": endpoint.pk,
        "topic": mapping.topic_filter,
        "payload": packet,
        "tenant_id": tenant.public_id,
        "revision": published.checksum,
        "qos": 1,
        "retained": False,
    }
    for changes in (
        {"topic": "other/voltage"},
        {"qos": 2},
        {"retained": True},
        {"revision": "old"},
    ):
        with pytest.raises(WorkerScopeError):
            MqttMessageProcessor.process(**{**args, **changes})
    with pytest.raises(DeviceEndpoint.DoesNotExist):
        MqttMessageProcessor.process(**{**args, "tenant_id": foreign.public_id})
    with pytest.raises(CollectorDecodeError):
        MqttMessageProcessor.process(**{**args, "topic": "meter/+"})
    for _ in range(2):
        MqttMessageProcessor.process(**args)
    assert calls[0].event_key == calls[1].event_key
    assert calls[0].observed_at == observed
    assert calls[0].value == 19.5
    mapping.value_path = "other"
    mapping.save(update_fields=["value_path"])
    with pytest.raises(WorkerScopeError, match="changed"):
        MqttMessageProcessor.process(**args)


@pytest.mark.postgres
@pytest.mark.django_db(transaction=True)
def test_authenticated_trap_normalizes_and_routes_a_scoped_event_once(
    commissioning_station, monkeypatch, settings
):
    tenant, foreign, measurement, new_device, execute = commissioning_station
    settings.ALERT_MONITORING_ENABLED = True
    entitled = True
    monkeypatch.setattr(
        "collectors.trap_receiver.processor.effective_capabilities",
        lambda _: EffectiveCapabilities(
            frozenset({"alerts"}), {"alerts.monitoring": ()} if entitled else {}, 0, 0
        ),
    )
    device = new_device("TRAP-1")
    ProtocolCapability.objects.create(
        device_model=device.device_model,
        protocol="SNMP_TRAP",
        can_poll=False,
        can_receive_events=True,
    )
    credential = CredentialProfile.objects.create(
        organization=device.organization,
        name="Receiver credential",
        credential_type="SNMP_V3",
        key_id="fixture",
        encrypted_secret=b"opaque-test-fixture",
    )
    mapping = SnmpMetricMapping.objects.create(
        device_model_metric=measurement, oid="1.3.6.1.4.1.20.4", scale=Decimal("0.1")
    )
    enterprise, notification = "1.3.6.1.4.1.20", "1.3.6.1.4.1.20.1"
    recovery = "1.3.6.1.4.1.20.2"
    unrelated_enterprise = "1.3.6.1.4.1.21"
    manifest = {
        "protocol": "SNMP_TRAP",
        "address": "192.0.2.9",
        "port": 162,
        "credential": str(credential.public_id),
        "profile": None,
        "mappings": [str(mapping.public_id)],
        "options": {
            "version": "3",
            "receiver": "test_receiver",
            "notifications": [
                {
                    "enterprise_oid": origin,
                    "notification_oid": oid,
                    "mappings": [str(mapping.public_id)],
                }
                for origin, oid in (
                    (enterprise, notification),
                    (enterprise, recovery),
                    (unrelated_enterprise, recovery),
                )
            ],
        },
    }
    assert execute(device, manifest, "stage")["mode"] == "event"
    execute(device, manifest, "publish")
    endpoint = device.endpoints.get()
    assert not endpoint.is_active and not hasattr(device, "collection_assignment")
    device.endpoints.update(is_active=True)
    AlertRule.objects.create(
        organization=device.organization,
        device=device,
        source_type="SNMP_TRAP",
        code="VOLTAGE",
        name="Voltage",
        trap_oid=notification,
        trap_clear_oid=recovery,
    )
    args = {
        "tenant_id": tenant.public_id,
        "endpoint_id": endpoint.pk,
        "receiver": "test_receiver",
        "authenticated_credential_id": credential.public_id,
        "event_id": uuid4(),
        "revision": device.configuration_revisions.get().checksum,
        "source_ip": "192.0.2.9",
        "source_port": 60162,
        "enterprise_oid": enterprise,
        "notification_oid": notification,
        "varbinds": {mapping.oid: 250},
    }
    for changes in (
        {"tenant_id": foreign.public_id},
        {"source_ip": "192.0.2.10"},
        {"receiver": "other"},
        {"authenticated_credential_id": uuid4()},
        {"notification_oid": enterprise},
        {"revision": "old"},
    ):
        with pytest.raises(WorkerScopeError):
            process_authenticated_trap(**{**args, **changes})
    event = process_authenticated_trap(**args)
    assert process_authenticated_trap(**args).pk == event.pk
    assert Decimal(event.varbinds[0]["value"]) == 25
    assert event.varbinds[0]["measurement"] == str(measurement.public_id)
    first = AlertInstance.objects.get()
    assert first.occurrence_count == 1
    assert first.occurrences.get(occurrence_type="TRIGGERED").details == {
        "trap_event": str(event.public_id)
    }
    with pytest.raises(WorkerScopeError, match="reused"):
        process_authenticated_trap(**{**args, "varbinds": {mapping.oid: 300}})
    assert TrapEvent.objects.count() == 1
    now = datetime.now(UTC)
    window = MaintenanceWindow.objects.create(
        organization=device.organization,
        name="Qualified suppression",
        starts_at=now - timedelta(minutes=1),
        ends_at=now + timedelta(minutes=1),
    )
    MaintenanceScope.objects.create(window=window, site=device.site, device=device)
    process_authenticated_trap(**{**args, "event_id": uuid4()})
    assert TrapEvent.objects.count() == 2
    assert AlertInstance.objects.get().occurrence_count == 1

    process_authenticated_trap(**{**args, "event_id": uuid4(), "notification_oid": recovery})
    assert AlertInstance.objects.get().status == "OPEN"
    window.is_active = False
    window.save(update_fields=["is_active"])
    with monkeypatch.context() as delayed:
        delayed.setattr(
            "collectors.trap_receiver.commissioned.timezone.now",
            lambda: now - timedelta(minutes=5),
        )
        process_authenticated_trap(**{**args, "event_id": uuid4(), "notification_oid": recovery})
    assert AlertInstance.objects.get().status == "OPEN"

    clear_args = {**args, "event_id": uuid4(), "notification_oid": recovery}
    clear_event = process_authenticated_trap(**clear_args)
    assert process_authenticated_trap(**clear_args).pk == clear_event.pk
    alert = AlertInstance.objects.get()
    assert alert.status == "RESOLVED"
    assert alert.occurrences.get(occurrence_type="RESOLVED").details == {
        "trap_event": str(clear_event.public_id)
    }
    with monkeypatch.context() as delayed:
        delayed.setattr(
            "collectors.trap_receiver.commissioned.timezone.now", lambda: event.received_at
        )
        process_authenticated_trap(**{**args, "event_id": uuid4()})
    assert not AlertInstance.objects.filter(status="OPEN").exists()

    entitled = False
    process_authenticated_trap(**{**args, "event_id": uuid4()})
    assert not AlertInstance.objects.filter(status="OPEN").exists()
    entitled = True
    process_authenticated_trap(**{**args, "event_id": uuid4()})
    assert AlertInstance.objects.get(status="OPEN").pk != alert.pk
    assert TrapEvent.objects.count() == 8
    process_authenticated_trap(**{**args, "event_id": uuid4(), "notification_oid": recovery})
    assert not AlertInstance.objects.filter(status="OPEN").exists()

    observed = datetime.now(UTC) - timedelta(hours=2)
    timed = {**args, "event_id": uuid4(), "observed_at": observed}
    for invalid in (observed.replace(tzinfo=None), datetime.now(UTC) + timedelta(minutes=1)):
        with pytest.raises(ValueError, match="observation time"):
            process_authenticated_trap(**{**timed, "observed_at": invalid})
    process_authenticated_trap(**{**timed, "event_id": uuid4()})
    assert not AlertInstance.objects.filter(status="OPEN").exists()
    old_rule = AlertRule.objects.get(code="VOLTAGE")
    old_rule.is_active = False
    old_rule.save(update_fields=["is_active"])
    AlertRule.objects.create(
        organization=device.organization,
        device=device,
        source_type="SNMP_TRAP",
        code="TIMED_VOLTAGE",
        name="Timestamped voltage",
        trap_oid=notification,
        trap_clear_oid=recovery,
    )
    observed += timedelta(seconds=1)
    timed["observed_at"] = observed
    barrier = Barrier(2)

    def deliver():
        try:
            barrier.wait(timeout=10)
            return process_authenticated_trap(**timed).pk
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as workers:
        one, two = workers.submit(deliver), workers.submit(deliver)
        assert one.result(timeout=30) == two.result(timeout=30)
    original = TrapEvent.objects.get(receiver_event_id=timed["event_id"])
    active = AlertInstance.objects.get(status="OPEN")
    assert original.observed_at == observed < original.received_at
    assert original.source_endpoint_id == endpoint.public_id
    assert original.configuration_revision_id == device.configuration_revisions.get().public_id
    assert active.occurrence_count == 1
    with pytest.raises(WorkerScopeError, match="reused"):
        process_authenticated_trap(**{**timed, "observed_at": observed - timedelta(seconds=1)})

    def send(seconds, oid):
        return process_authenticated_trap(
            **{
                **timed,
                "event_id": uuid4(),
                "notification_oid": oid,
                "observed_at": observed + timedelta(seconds=seconds),
            }
        )

    send(-1, recovery)
    send(0, recovery)
    process_authenticated_trap(
        **{
            **timed,
            "event_id": uuid4(),
            "enterprise_oid": unrelated_enterprise,
            "notification_oid": recovery,
            "observed_at": observed + timedelta(seconds=10),
        }
    )
    active.refresh_from_db()
    assert active.status == "OPEN"
    MaintenanceWindow.objects.create(
        organization=device.organization,
        name="Past maintenance",
        starts_at=observed + timedelta(seconds=1),
        ends_at=observed + timedelta(seconds=3),
    )
    assert send(2, recovery).processing_status == "SUPPRESSED"
    assert AlertInstance.objects.get(pk=active.pk).status == "OPEN"
    timely_clear = send(4, recovery)
    send(5, recovery)
    send(3, notification)
    assert not AlertInstance.objects.filter(status="OPEN").exists()
    assert active.occurrences.get(occurrence_type="RESOLVED").details == {
        "trap_event": str(timely_clear.public_id)
    }
    credential.is_active = False
    credential.save(update_fields=["is_active"])
    with pytest.raises(WorkerScopeError):
        send(6, notification)
