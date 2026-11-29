import json
from io import StringIO
from uuid import uuid4

import pytest
from apps.catalog.models import Unit
from apps.configuration.models import CollectionProfile, CollectionProfileMetric
from apps.credentials.models import CredentialProfile
from apps.devices.models import Device
from apps.devices.protocol_setup import parse_protocol_setup
from apps.metrics.models import DeviceModelMetric, Metric, ModbusMetricMapping, MqttMetricMapping
from apps.protocols.models import ProtocolCapability
from apps.scheduler.models import CollectionSchedule
from apps.users.models import User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError

from .test_worker_tenant_scope import resources as resources


def test_event_and_poll_contracts_are_distinct():
    mqtt = {
        "protocol": "MQTT",
        "address": "broker.example",
        "port": 8883,
        "profile": None,
        "credential": None,
        "mappings": [str(uuid4())],
        "options": {"tls_enabled": True, "clean_session": False, "keepalive_seconds": 30},
    }
    assert parse_protocol_setup(mqtt)[0] == "MQTT"
    with pytest.raises(ValidationError, match="Only polling"):
        parse_protocol_setup({**mqtt, "profile": str(uuid4())})
    with pytest.raises(ValidationError, match="require TLS"):
        parse_protocol_setup(
            {
                **mqtt,
                "credential": str(uuid4()),
                "options": {**mqtt["options"], "tls_enabled": False},
            }
        )
    with pytest.raises(ValidationError, match="match the selected protocol"):
        parse_protocol_setup({**mqtt, "options": {**mqtt["options"], "password": "example"}})
    with pytest.raises(ValidationError):
        parse_protocol_setup({**mqtt, "address": "https://example.test/user?secret=value"})


@pytest.mark.postgres
@pytest.mark.django_db
def test_two_tenants_stage_and_publish_polling_and_event_contracts(resources, tmp_path):
    tenants, endpoints = resources
    admin = User.objects.create_superuser(email="protocol-admin@example.test")
    reader = User.objects.create_user(email="protocol-reader@example.test")
    model = endpoints[0].device.device_model
    measurement = DeviceModelMetric.objects.create(
        device_model=model,
        metric=Metric.objects.create(
            code="voltage",
            name="Voltage",
            semantic="GAUGE",
            value_type="NUMERIC",
            canonical_unit=Unit.objects.create(code="v", name="Volt", symbol="V"),
        ),
    )
    modbus = ModbusMetricMapping.objects.create(
        device_model_metric=measurement, address=100, data_type="FLOAT32", register_count=2
    )
    mqtt = MqttMetricMapping.objects.create(
        device_model_metric=measurement, topic_filter="factory/measurements", value_path="voltage"
    )
    profile = CollectionProfile.objects.create(code="voltage", name="Voltage collection")
    CollectionProfileMetric.objects.create(profile=profile, device_model_metric=measurement)
    foreign_credential = CredentialProfile.objects.create(
        organization=endpoints[0].device.organization,
        name="Other customer's credential",
        credential_type="TOKEN",
        key_id="test",
        encrypted_secret=b"sample secret unavailable to commissioning",
    )
    document = tmp_path / "commissioning.json"
    for (tenant, base), protocol, options, mapping in zip(
        zip(tenants, endpoints, strict=True),
        ("MODBUS_TCP", "MQTT"),
        (
            {"unit_id": 1, "timeout_seconds": 3, "max_registers_per_request": 120},
            {"tls_enabled": True, "clean_session": False, "keepalive_seconds": 30},
        ),
        (modbus, mqtt),
        strict=True,
    ):
        is_polling = protocol == "MODBUS_TCP"
        ProtocolCapability.objects.create(
            device_model=model, protocol=protocol, can_poll=is_polling, can_subscribe=not is_polling
        )
        device = Device.objects.create(
            organization=base.device.organization,
            site=base.device.site,
            device_model=model,
            code="METER",
            name="Meter",
        )
        manifest = {
            "protocol": protocol,
            "options": options,
            "port": 502 if is_polling else 8883,
            "address": "192.0.2.10",
            "profile": str(profile.public_id) if is_polling else None,
            "credential": None,
            "mappings": [str(mapping.public_id)],
        }
        document.write_text(json.dumps(manifest))
        args = ("--tenant", str(tenant.public_id), "--device", str(device.public_id))
        with pytest.raises(CommandError, match="unavailable"):
            call_command(
                "configure_protocol", str(document), *args, "--actor", str(reader.public_id)
            )
        args += ("--actor", str(admin.public_id))
        with pytest.raises(CommandError, match="Stage"):
            call_command("configure_protocol", str(document), *args, "--publish")
        assert not device.endpoints.exists()
        if not is_polling:
            document.write_text(
                json.dumps({**manifest, "credential": str(foreign_credential.public_id)})
            )
            with pytest.raises(CommandError, match="unavailable"):
                call_command("configure_protocol", str(document), *args, "--stage")
            assert not device.endpoints.exists()
            document.write_text(json.dumps(manifest))
        preview = StringIO()
        call_command("configure_protocol", str(document), *args, stdout=preview)
        assert json.loads(preview.getvalue())["endpoint"] is None
        call_command("configure_protocol", str(document), *args, "--stage", stdout=StringIO())
        for _ in range(2):
            published = StringIO()
            call_command("configure_protocol", str(document), *args, "--publish", stdout=published)
            assert json.loads(published.getvalue())["revision"] == 1
        staged_endpoint = device.endpoints.get()
        assert not staged_endpoint.is_active and not staged_endpoint.is_primary
        assert not CollectionSchedule.objects.filter(device=device).exists()
        snapshot = device.configuration_revisions.get().snapshot
        assert snapshot["mappings"][0]["unit"] == "v"
        assert snapshot["protocol"] == protocol
        assert (
            ("metric_ids" in snapshot["collection"])
            if is_polling
            else snapshot["collection"] is None
        )
        if is_polling:
            assert not device.collection_assignment.is_active
        else:
            assert not hasattr(device, "collection_assignment")
        staged_endpoint.is_active = True
        staged_endpoint.save(update_fields=["is_active"])
        with pytest.raises(CommandError, match="reviewed cutover"):
            call_command("configure_protocol", str(document), *args, "--stage")


@pytest.mark.postgres
@pytest.mark.django_db
def test_snmp_publication_keeps_encrypted_credentials_private(resources, tmp_path, monkeypatch):
    from apps.metrics.models import SnmpMetricMapping
    from cryptography.fernet import Fernet

    (tenant, _), (base, _) = resources
    device = Device.objects.create(
        code="SNMP-METER",
        name="Potable water meter",
        organization=base.device.organization,
        site=base.device.site,
        device_model=base.device.device_model,
    )
    ProtocolCapability.objects.create(device_model=device.device_model, protocol="SNMP")
    measurement = DeviceModelMetric.objects.create(
        device_model=device.device_model,
        metric=Metric.objects.create(
            code="water-flow",
            name="Water flow",
            semantic="GAUGE",
            value_type="NUMERIC",
            canonical_unit=Unit.objects.create(
                code="lpm", name="Litres per minute", symbol="L/min"
            ),
        ),
    )
    preferred = SnmpMetricMapping.objects.create(
        device_model_metric=measurement, oid="1.3.6.1.4.1.100", priority=1
    )
    fallback = SnmpMetricMapping.objects.create(
        device_model_metric=measurement, oid="1.3.6.1.4.1.101", priority=2
    )
    profile = CollectionProfile.objects.create(code="flow", name="Flow")
    CollectionProfileMetric.objects.create(profile=profile, device_model_metric=measurement)
    monkeypatch.setenv("CREDENTIAL_ACTIVE_KEY_ID", "qualification")
    monkeypatch.setenv(
        "CREDENTIAL_ENCRYPTION_KEYS", f"qualification:{Fernet.generate_key().decode()}"
    )
    credential = CredentialProfile(
        organization=device.organization,
        name="Read-only meter credential",
        credential_type="SNMP_V3",
    )
    credential.set_secret({"username": "test-user", "auth_key": "qualification-only-secret"})
    credential.save()
    actor = User.objects.create_superuser(email="snmp-commissioning@example.test")
    template = {
        "protocol": "SNMP",
        "address": "192.0.2.11",
        "port": 161,
        "credential": str(credential.public_id),
        "profile": str(profile.public_id),
        "options": {"version": "3", "timeout_seconds": 3, "retries": 1, "max_oids_per_request": 10},
    }
    path = tmp_path / "snmp.json"
    args = (
        str(path),
        "--actor",
        str(actor.public_id),
        "--tenant",
        str(tenant.public_id),
        "--device",
        str(device.public_id),
    )
    path.write_text(json.dumps({**template, "mappings": [str(fallback.public_id)]}))
    with pytest.raises(CommandError, match="active mappings actually selected"):
        call_command("configure_protocol", *args, "--stage")
    assert not device.endpoints.exists()

    path.write_text(json.dumps({**template, "mappings": [str(preferred.public_id)]}))
    output = StringIO()
    call_command("configure_protocol", *args, "--stage", stdout=output)
    call_command("configure_protocol", *args, "--publish", stdout=output)
    snapshot = device.configuration_revisions.get().snapshot
    assert snapshot["credential"] == str(credential.public_id)
    assert snapshot["mappings"][0]["oid"] == preferred.oid
    assert "qualification-only-secret" not in json.dumps(snapshot) + output.getvalue()
    assert device.endpoints.get().credential_id == credential.pk


@pytest.mark.postgres
@pytest.mark.django_db
def test_equipment_catalog_is_transactional_reusable_and_versioned(resources, tmp_path):
    from apps.catalog.models import Utility
    from apps.configuration.models import EquipmentKind, EquipmentTemplate
    from apps.configuration.services.equipment_catalog import UTILITIES

    _, (endpoint, _) = resources
    actor = User.objects.create_superuser(email="equipment-catalog@example.test")
    Unit.objects.create(code="kg", name="Kilogram", symbol="kg")
    templates = [
        {
            "code": str(kind),
            "name": kind.label,
            "kind": str(kind),
            "device_model": str(endpoint.device.device_model.public_id),
            "profile": None,
            "roles": {
                "output": {"required": True, "semantic": "INCREMENTAL", "unit": "kg"},
                "status": {"required": False, "semantic": "STATE", "unit": None},
            },
        }
        for kind in EquipmentKind
        if kind != EquipmentKind.OTHER
    ]
    manifest = {"utilities": list(UTILITIES), "templates": templates}
    path = tmp_path / "catalog.json"
    args = (str(path), "--actor", str(actor.public_id))
    path.write_text(json.dumps(manifest))
    preview = StringIO()
    call_command("configure_equipment_catalog", *args, stdout=preview)
    assert not EquipmentTemplate.objects.exists() and not Utility.objects.exists()
    assert set(json.loads(preview.getvalue())["utilities"]) == set(UTILITIES)
    templates[0]["roles"]["output"]["unit"] = "unknown"
    path.write_text(json.dumps(manifest))
    with pytest.raises(CommandError, match="active engineering unit"):
        call_command("configure_equipment_catalog", *args, "--publish")
    assert not EquipmentTemplate.objects.exists() and not Utility.objects.exists()
    templates[0]["roles"]["output"]["unit"] = "kg"
    path.write_text(json.dumps(manifest))
    for _ in range(2):
        call_command("configure_equipment_catalog", *args, "--publish", stdout=StringIO())
    assert EquipmentTemplate.objects.count() == 11 and Utility.objects.count() == 7
    templates[0]["name"] = "Conflicting version"
    path.write_text(json.dumps(manifest))
    with pytest.raises(CommandError, match="new template code"):
        call_command("configure_equipment_catalog", *args, "--publish")
