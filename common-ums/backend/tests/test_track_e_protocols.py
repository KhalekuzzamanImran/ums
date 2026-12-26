"""Track E per protocol: backend publication to a separate collector process over HTTPS.

Opt-in (``UMS_QUALIFY_TRACK_E=1``), like the four-application scenario. It needs the
disposable loopback Redis in ``EDGE_TEST_DISPOSABLE_REDIS_URL`` and Docker with the
``eclipse-mosquitto:2.0`` image for a disposable TLS broker on loopback.
Like the four-application scenario it requires an empty Redis database, so run each
Track E test in its own invocation once earlier admission keys have expired (~60 s).

The backend commissions and publishes Modbus TCP, Modbus RTU over TCP, SNMPv3 polling,
SNMPv3 notifications and MQTT endpoints for one collector. The collector runs as its own
process (``ums_edge.protocol_qualification``) with the production client, supervisor,
buffer and adapters; only the field devices are loopback stand-ins. A synthetic signed
license grants the protocol features; the vendor exchange itself is covered by
``test_track_e_integration``. Nothing contacts real equipment.

Negative cases on the same wire: an unlicensed protocol cannot be published; a setting
the collector cannot honor is refused by the collector; an unpublished notification is
withheld; a duplicate event is stored once; another tenant cannot publish or read; a
removed entitlement stops only its protocol; a revoked collector credential is refused and
the collector keeps its undelivered batches.
"""

import json
import os
import shutil
import socket
import subprocess
import time
from decimal import Decimal
from uuid import uuid4

import pytest
import redis
from apps.alerts.models import TrapEvent
from apps.capabilities.effective import EDGE_FEATURES
from apps.capabilities.services import configure_tenant, publish_catalog
from apps.configuration.models import CollectionProfile, CollectionProfileMetric
from apps.credentials.models import CredentialProfile
from apps.devices.models import Gateway
from apps.edge.models import EdgeCollector
from apps.metrics.models import ModbusMetricMapping, MqttMetricMapping, SnmpMetricMapping
from apps.protocols.models import ProtocolCapability
from apps.telemetry.models import NumericTelemetry
from apps.users.models import User

from .test_edge_protocol_entitlements import CATALOG, Vendor
from .test_protocol_extensions import commissioning_station as commissioning_station
from .test_track_e_integration import (
    COLLECTOR,
    MINIMUM_FREE_BYTES,
    _Backend,
    _command,
    _environment,
    _free_memory,
    _https_json,
    _pki,
    _verify_redis,
)
from .test_worker_tenant_scope import resources as resources

pytestmark = [pytest.mark.postgres, pytest.mark.django_db(transaction=True)]

BROKER_IMAGE = "eclipse-mosquitto:2.0"
ALL_PROTOCOLS = {"bms.edge", "edge.modbus", "edge.snmp", "edge.snmp.events", "edge.mqtt"}
SNMP_USER = {
    "user": "qualification",
    "auth_protocol": "SHA256",
    "auth_key": "synthetic-auth-1",
    "priv_protocol": "AES128",
    "priv_key": "synthetic-priv-1",
}
# Values the collector-side stand-ins serve, after the published 0.1 scale (MQTT is unscaled).
EXPECTED = {"MODBUS_TCP": 230.5, "MODBUS_RTU_TCP": 229.0, "SNMP": 229.5, "MQTT": 231.5}


def _docker(*arguments, check=True):
    """Run the resolved Docker CLI with fixed arguments (no shell)."""
    return subprocess.run(  # noqa: S603 - fixed arguments, absolute executable
        [shutil.which("docker") or "docker-not-found", *arguments],
        check=check,
        capture_output=True,
        timeout=60,
    )


def _free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class _Broker:
    """A disposable mosquitto on loopback with TLS from the Track E CA and two users."""

    def __init__(self, directory, pki, users):
        self.directory, self.port = directory, _free_port()
        self.name = f"ums-tracke-mqtt-{uuid4().hex[:8]}"
        directory.mkdir()
        shutil.copy(pki["ca"], directory / "ca.crt")
        shutil.copy(pki["leaf"], directory / "server.crt")
        shutil.copy(pki["leaf-key"], directory / "server.key")
        (directory / "acl").write_text(
            "user collector\ntopic read meter/#\n\nuser device\ntopic write meter/#\n"
        )
        (directory / "mosquitto.conf").write_text(
            "listener 8883\ncafile /mosquitto/config/ca.crt\n"
            "certfile /mosquitto/config/server.crt\nkeyfile /mosquitto/config/server.key\n"
            "tls_version tlsv1.2\nallow_anonymous false\n"
            "password_file /mosquitto/config/passwd\nacl_file /mosquitto/config/acl\n"
        )
        (directory / "passwd").write_text("")
        mount = f"{directory}:/mosquitto/config"
        for user, password in users.items():
            _docker(
                "run",
                "--rm",
                "-v",
                mount,
                BROKER_IMAGE,
                "mosquitto_passwd",
                "-b",
                "/mosquitto/config/passwd",
                user,
                password,
            )
        _docker(
            "run",
            "-d",
            "--name",
            self.name,
            "--label",
            "purpose=ums-track-e-protocols",
            "-p",
            f"127.0.0.1:{self.port}:8883",
            "-v",
            mount,
            BROKER_IMAGE,
        )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=1):
                    return
            except OSError:
                time.sleep(0.25)
        self.close()
        raise AssertionError("The disposable broker did not start.")

    def close(self):
        # Only the container this test created.
        _docker("rm", "-f", self.name, check=False)


class _Driver:
    """The collector's protocol qualification runner as a separate process."""

    def __init__(
        self, tmp_path, name, mode, *, backend, pki, broker, credentials, secrets, buffer, **extra
    ):
        self.ports, self.publish = (
            tmp_path / f"{name}-ports.json",
            tmp_path / f"{name}-assignments.json",
        )
        command = [
            "uv",
            "run",
            "--locked",
            "python",
            "-m",
            "ums_edge.protocol_qualification",
            "--mode",
            mode,
            "--base-url",
            backend.url,
            "--credential-file",
            str(credentials),
            "--ca-file",
            str(pki["ca"]),
            "--buffer",
            str(buffer),
            "--secrets",
            str(secrets),
            "--mqtt-host",
            "127.0.0.1",
            "--mqtt-port",
            str(broker.port),
            "--mqtt-ca-file",
            str(pki["ca"]),
        ]
        if mode != "send-only":
            command += ["--ports-out", str(self.ports), "--wait-for", str(self.publish)]
        for key, value in extra.items():
            command += [f"--{key.replace('_', '-')}", str(value)]
        self.process = subprocess.Popen(  # noqa: S603 - fixed sibling command
            command,
            cwd=COLLECTOR,
            env=_environment(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def simulator_ports(self, timeout=90):
        deadline = time.monotonic() + timeout
        while not self.ports.exists():
            if self.process.poll() is not None or time.monotonic() > deadline:
                raise AssertionError(self.process.communicate()[1][-4000:])
            time.sleep(0.2)
        return json.loads(self.ports.read_text())

    def assign(self, assignments):
        staging = self.publish.with_suffix(".tmp")
        staging.write_text(json.dumps({"assignments": assignments}))
        staging.replace(self.publish)

    def report(self, timeout=180):
        stdout, stderr = self.process.communicate(timeout=timeout)
        assert self.process.returncode == 0, stderr[-4000:]
        return json.loads(stdout.strip().splitlines()[-1])


@pytest.fixture
def plant(commissioning_station, settings):
    tenant, foreign, measurement, new_device, execute = commissioning_station
    admin = User.objects.create_superuser(email="track-e-protocols@example.test")
    publish_catalog(CATALOG, actor=admin)
    configure_tenant(
        tenant.public_id, actor=admin, modules=["bms", "edge"], features=sorted(EDGE_FEATURES)
    )
    vendor = Vendor(settings, tenant, admin)
    probe = new_device("SITE-PROBE")

    def profile(code):
        record = CollectionProfile.objects.create(
            code=f"p-{code}", name=code, interval_seconds=2, timeout_seconds=1, retry_count=0
        )
        CollectionProfileMetric.objects.create(profile=record, device_model_metric=measurement)
        return record

    def credential(device, kind):
        return CredentialProfile.objects.create(
            organization=device.organization,
            name=f"{kind} {device.code}",
            credential_type=kind,
            key_id="qualification",
            encrypted_secret=b"opaque-qualification-fixture",
        )

    def commission(
        code,
        protocol,
        address,
        port,
        *,
        options,
        mapping,
        profile_code=None,
        credential_type=None,
        gateway=None,
        capability=None,
    ):
        device = new_device(code)
        ProtocolCapability.objects.get_or_create(
            device_model=device.device_model, protocol=protocol, defaults=capability or {}
        )
        secret = credential(device, credential_type) if credential_type else None
        manifest = {
            "protocol": protocol,
            "address": address,
            "port": port,
            "credential": str(secret.public_id) if secret else None,
            "profile": str(profile(profile_code or code).public_id)
            if profile_code is not False
            else None,
            "mappings": [str(mapping.public_id)],
            "options": options,
        }
        if gateway:
            manifest["gateway"] = str(gateway.public_id)
        execute(device, manifest, "stage")
        execute(device, manifest, "publish")
        return device, device.endpoints.get(), secret

    register = ModbusMetricMapping.objects.get_or_create(
        device_model_metric=measurement,
        address=20,
        data_type="UINT16",
        register_count=1,
        defaults={"scale": Decimal("0.1")},
    )[0]
    polled = SnmpMetricMapping.objects.get_or_create(
        device_model_metric=measurement,
        oid="1.3.6.1.4.1.20.7.0",
        defaults={"scale": Decimal("0.1")},
    )[0]
    trapped = SnmpMetricMapping.objects.get_or_create(
        device_model_metric=measurement, oid="1.3.6.1.4.1.20.4", defaults={"scale": Decimal("0.1")}
    )[0]
    topic = MqttMetricMapping.objects.get_or_create(
        device_model_metric=measurement, topic_filter="meter/voltage", value_path="voltage"
    )[0]
    return {
        "tenant": tenant,
        "foreign": foreign,
        "admin": admin,
        "vendor": vendor,
        "site": probe.site,
        "commission": commission,
        "register": register,
        "polled": polled,
        "trapped": trapped,
        "topic": topic,
        "Gateway": Gateway,
    }


def _publish(actor, collector, endpoint):
    return _command(
        "configure_edge",
        *actor,
        "publish-endpoint",
        "--collector",
        str(collector.public_id),
        "--endpoint",
        str(endpoint.public_id),
    )["assignment"]


def test_each_protocol_crosses_the_process_boundary(plant, settings, tmp_path):
    if os.environ.get("UMS_QUALIFY_TRACK_E") != "1":
        pytest.skip("Opt-in synthetic protocol scenario (UMS_QUALIFY_TRACK_E=1).")
    redis_url = os.environ.get("EDGE_TEST_DISPOSABLE_REDIS_URL")
    if not redis_url:
        pytest.skip("Needs a disposable loopback Redis (EDGE_TEST_DISPOSABLE_REDIS_URL).")
    if (
        shutil.which("docker") is None
        or _docker("image", "inspect", BROKER_IMAGE, check=False).returncode
    ):
        pytest.skip(f"Needs Docker and the {BROKER_IMAGE} image for the disposable broker.")
    if _free_memory() < MINIMUM_FREE_BYTES:
        pytest.skip("Track E needs at least 3.40 GiB free after PostgreSQL and Redis start.")
    _verify_redis(redis_url)
    assert COLLECTOR.is_dir()

    settings.EDGE_API_ENABLED = True
    settings.EDGE_MULTI_CONTROLLER_ENABLED = True
    settings.EDGE_PROTOCOL_ASSIGNMENTS_ENABLED = True
    settings.EDGE_INGESTION_REDIS_URL = redis_url
    settings.ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    tenant, admin, commission = plant["tenant"], plant["admin"], plant["commission"]
    actor = ("--actor", str(admin.public_id), "--tenant", str(tenant.public_id))
    pki = _pki(tmp_path)
    passwords = {"collector": uuid4().hex, "device": uuid4().hex}
    broker = _Broker(tmp_path / "broker", pki, passwords)
    backend = None
    try:
        # License without MQTT first: publication of an unlicensed protocol is refused.
        plant["vendor"].issue(ALL_PROTOCOLS - {"edge.mqtt"}, devices=10)
        credentials = tmp_path / "collector.json"
        registered = _command(
            "configure_edge",
            *actor,
            "register",
            "--site",
            str(plant["site"].public_id),
            "--name",
            "Protocol gateway",
            "--credential-out",
            str(credentials),
        )
        collector = EdgeCollector.objects.get(public_id=registered["collector"])
        backend = _Backend(pki["leaf"], pki["leaf-key"])
        buffer = tmp_path / "collector-buffer.sqlite3"
        secrets = tmp_path / "secrets.json"
        common = dict(
            backend=backend,
            pki=pki,
            broker=broker,
            credentials=credentials,
            secrets=secrets,
            buffer=buffer,
        )

        v3 = {"type": "snmp_v3", **SNMP_USER}
        devices_secrets = {
            "references": {},
            "snmp_device": v3,
            "mqtt_device": {"username": "device", "password": passwords["device"]},
        }
        secrets.write_text(json.dumps(devices_secrets))
        driver = _Driver(
            tmp_path,
            "first",
            "full",
            seconds=90,
            until_sent=3,
            stray_notification="1.3.6.1.4.1.20.99",
            **common,
        )
        ports = driver.simulator_ports()
        gateway = plant["Gateway"].objects.create(
            code="QUAL-BUS",
            name="Qualification gateway",
            organization=collector.site.organization,
            site=collector.site,
            max_concurrency=1,
        )
        modbus_options = {"unit_id": 1, "timeout_seconds": 1, "max_registers_per_request": 125}
        snmp_options = {
            "version": "3",
            "timeout_seconds": 1,
            "retries": 1,
            "max_oids_per_request": 10,
        }
        devices, endpoints = {}, {}
        devices["MODBUS_TCP"], endpoints["MODBUS_TCP"], _ = commission(
            "Q-MB",
            "MODBUS_TCP",
            "127.0.0.1",
            ports["modbus_tcp"],
            options=modbus_options,
            mapping=plant["register"],
        )
        devices["MODBUS_RTU_TCP"], endpoints["MODBUS_RTU_TCP"], _ = commission(
            "Q-RTU",
            "MODBUS_RTU_TCP",
            "127.0.0.1",
            ports["modbus_rtu_tcp"],
            options=modbus_options,
            mapping=plant["register"],
            gateway=gateway,
        )
        devices["SNMP"], endpoints["SNMP"], snmp_secret = commission(
            "Q-SNMP",
            "SNMP",
            "127.0.0.1",
            ports["snmp"],
            options=snmp_options,
            mapping=plant["polled"],
            credential_type="SNMP_V3",
        )
        # Retries the backend accepts (<= 10) but the collector caps at 5: refused there.
        devices["UNSUPPORTED"], endpoints["UNSUPPORTED"], unsupported_secret = commission(
            "Q-SNMP-X",
            "SNMP",
            "127.0.0.1",
            ports["snmp"],
            options={**snmp_options, "retries": 7},
            mapping=plant["polled"],
            credential_type="SNMP_V3",
        )
        devices["SNMP_TRAP"], endpoints["SNMP_TRAP"], trap_secret = commission(
            "Q-TRAP",
            "SNMP_TRAP",
            "127.0.0.1",
            162,
            profile_code=False,
            credential_type="SNMP_V3",
            capability={"can_poll": False, "can_receive_events": True},
            mapping=plant["trapped"],
            options={
                "version": "3",
                "receiver": "edge_receiver",
                "notifications": [
                    {
                        "enterprise_oid": "1.3.6.1.4.1.20",
                        "notification_oid": "1.3.6.1.4.1.20.1",
                        "mappings": [str(plant["trapped"].public_id)],
                    }
                ],
            },
        )
        devices["MQTT"], endpoints["MQTT"], mqtt_secret = commission(
            "Q-MQTT",
            "MQTT",
            "127.0.0.1",
            broker.port,
            profile_code=False,
            credential_type="USER_PASSWORD",
            capability={"can_poll": False, "can_subscribe": True},
            mapping=plant["topic"],
            options={"tls_enabled": True, "clean_session": False, "keepalive_seconds": 30},
        )
        devices_secrets["references"] = {
            str(snmp_secret.public_id): v3,
            str(unsupported_secret.public_id): v3,
            str(trap_secret.public_id): v3,
            str(mqtt_secret.public_id): {
                "type": "mqtt",
                "username": "collector",
                "password": passwords["collector"],
            },
        }
        secrets.write_text(json.dumps(devices_secrets))

        with pytest.raises(Exception, match="(?i)entitlement"):
            _publish(actor, collector, endpoints["MQTT"])
        plant["vendor"].issue(ALL_PROTOCOLS, devices=10)
        # Another tenant cannot publish this tenant's endpoint to this collector.
        foreign = ("--actor", str(admin.public_id), "--tenant", str(plant["foreign"].public_id))
        with pytest.raises(Exception):  # noqa: B017 - not found under the other tenant
            _publish(foreign, collector, endpoints["MODBUS_TCP"])
        assignments = {
            name: _publish(actor, collector, endpoint) for name, endpoint in endpoints.items()
        }
        driver.assign(list(assignments.values()))
        report = driver.report()

        health = report["assignments"]
        for name in ("MODBUS_TCP", "MODBUS_RTU_TCP", "SNMP", "SNMP_TRAP", "MQTT"):
            assert health[assignments[name]]["observations"] >= 1, (name, report)
        assert health[assignments["UNSUPPORTED"]]["observations"] == 0, report
        assert health[assignments["UNSUPPORTED"]]["last_error"], report
        assert report["sender"]["quarantined"] == 0, report
        assert report["devices"]["modbus_tcp"]["refused"] == 0
        assert report["devices"]["snmp_agent_requests"] == ["GetRequestPDU"]
        assert report["published"]["stray"] is True
        for name, value in EXPECTED.items():
            stored = NumericTelemetry.objects.filter(device=devices[name])
            assert stored.exists(), (name, report)
            assert {float(row) for row in stored.values_list("value", flat=True)} == {value}, name
            assert all(row.observed_tenant_id == tenant.public_id for row in stored)
        assert not NumericTelemetry.objects.filter(device=devices["UNSUPPORTED"]).exists()
        events = TrapEvent.objects.filter(source_endpoint_id=endpoints["SNMP_TRAP"].public_id)
        assert events.all().count() >= 1
        assert set(events.values_list("trap_oid", flat=True)) == {"1.3.6.1.4.1.20.1"}
        assert {Decimal(str(event.varbinds[0]["value"])) for event in events} == {Decimal(25)}
        with redis.Redis.from_url(redis_url) as cache:
            assert cache.keys(f"common-ums:edge:v2:{{{tenant.public_id}}}*")

        # Duplicate delivery over HTTPS: the same event identity is stored once.
        token = json.loads(credentials.read_text(encoding="utf-8"))["token"]
        machine = {"Authorization": f"Edge {token}"}
        events_url = (
            f"{backend.url}/api/v1/edge/v2/{collector.public_id}/assignments/"
            f"{assignments['SNMP_TRAP']}/events/"
        )
        status, config = _https_json(
            f"{backend.url}/api/v1/edge/v2/{collector.public_id}/assignments/"
            f"{assignments['SNMP_TRAP']}/protocol-configuration/",
            pki,
            headers=machine,
        )
        assert status == 200
        duplicate = {
            "revision": config["revision"],
            "events": [
                {
                    "event_id": str(uuid4()),
                    "source_ip": "127.0.0.1",
                    "source_port": 60162,
                    "enterprise_oid": "1.3.6.1.4.1.20",
                    "notification_oid": "1.3.6.1.4.1.20.1",
                    "varbinds": {"1.3.6.1.4.1.20.4": 250},
                }
            ],
        }
        before = events.all().count()
        first = _https_json(events_url, pki, data=duplicate, headers=machine)
        second = _https_json(events_url, pki, data=duplicate, headers=machine)
        assert first[0] == 200 and second == first, (first, second)
        assert events.all().count() == before + 1, (first, before)
        assert TrapEvent.objects.filter(public_id=first[1]["events"][0]).exists()
        # The collector's token cannot address another collector.
        status, _ = _https_json(
            f"{backend.url}/api/v1/edge/v2/{uuid4()}/assignments/", pki, headers=machine
        )
        assert status in (401, 403, 404)

        # Entitlement removal stops only that protocol; the others keep delivering.
        plant["vendor"].issue(ALL_PROTOCOLS - {"edge.mqtt"}, devices=10)
        counts = {
            name: NumericTelemetry.objects.filter(device=devices[name]).count() for name in EXPECTED
        }
        driver = _Driver(tmp_path, "second", "full", seconds=25, until_sent=2, informs=0, **common)
        driver.simulator_ports()
        driver.assign([assignments[name] for name in ("MODBUS_TCP", "MQTT")])
        removed = driver.report()
        assert removed["sender"]["state"] != "REFUSED", removed["sender"]
        assert (
            NumericTelemetry.objects.filter(device=devices["MODBUS_TCP"]).count()
            > counts["MODBUS_TCP"]
        )
        assert NumericTelemetry.objects.filter(device=devices["MQTT"]).count() == counts["MQTT"]
        assert removed["assignments"][assignments["MQTT"]]["observations"] == 0, removed

        # Revocation fails closed, and the collector keeps what it could not deliver.
        held = _Driver(tmp_path, "held", "collect-only", seconds=6, informs=0, **common)
        held.simulator_ports()
        held.assign([assignments["MODBUS_TCP"]])
        pending = held.report()["buffer"]["pending_batches"]
        assert pending >= 1
        _command("configure_edge", *actor, "revoke", "--collector", str(collector.public_id))
        stored = NumericTelemetry.objects.filter(device=devices["MODBUS_TCP"]).count()
        refused = _Driver(tmp_path, "refused", "send-only", **common).report()
        assert refused["sender"]["state"] == "REFUSED", refused
        assert refused["buffer"]["pending_batches"] == pending
        assert NumericTelemetry.objects.filter(device=devices["MODBUS_TCP"]).count() == stored
    finally:
        if backend:
            backend.close()
        broker.close()
