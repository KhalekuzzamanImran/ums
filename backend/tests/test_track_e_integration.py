"""Track E: synthetic four-application scenario through real network boundaries.

Opt-in (``UMS_QUALIFY_TRACK_E=1``); it starts sibling applications from
``../ums-license-server`` and ``../ums-edge-collector`` with their own locked
interpreters and needs a disposable loopback Redis in ``EDGE_TEST_DISPOSABLE_REDIS_URL``.

Boundaries exercised for real:

1. vendor authority: this backend's ``license_exchange --submit/--poll`` talks HTTPS
   (synthetic CA, verification on) to the license server's online activation queue;
   the signed response is verified with the disposable vendor key and imported;
2. edge collector: the collector's own ``Client``/``Supervisor``/``BACnetIP`` retrieve,
   validate and acknowledge the published assignment over HTTPS, read a loopback
   synthetic BACnet/IP device, and submit durable v2 batches (no direct database
   insertion); shared Redis admission is real;
3. tenant read API: a tenant user logs in over HTTPS and reads the scoped latest
   values the frontend displays;
4. fail-closed revocation: after the collector credential is revoked, buffered batches
   are refused and retained by the collector, and nothing new is stored.

Stand-ins, stated plainly: the field device is a synthetic loopback responder; the
vendor review decision is taken by the license server's qualification harness; the
frontend browser is not driven here (its pages read the same API, see UI-04).
"""

import ctypes
import datetime as dt
import ipaddress
import json
import os
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from contextlib import closing
from io import StringIO
from pathlib import Path
from queue import Empty, Queue
from uuid import uuid4

import pytest
import redis
from apps.capabilities.effective import effective_capabilities
from apps.capabilities.services import configure_tenant, publish_catalog
from apps.devices.models import BacnetController
from apps.edge.models import EdgeCollector
from apps.licensing.models import Installation
from apps.metrics.models import DeviceModelMetric, Metric
from apps.organizations.models import OrganizationMembership, Role
from apps.telemetry.models import NumericTelemetry
from apps.tenancy.models import MembershipStatus, TenantMembership
from apps.users.models import User
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.core.servers.basehttp import ThreadedWSGIServer, WSGIRequestHandler
from django.test.utils import override_settings

from .test_worker_tenant_scope import resources as resources

pytestmark = [pytest.mark.postgres, pytest.mark.django_db(transaction=True)]

WORKSPACE = Path(__file__).resolve().parents[3]
LICENSE_SERVER = WORKSPACE / "ums-license-server"
COLLECTOR = WORKSPACE / "ums-edge-collector"
RUNTIME_MEMORY_FLOOR_BYTES = 3 * 1024**3
# Reserve 400 MiB for the sibling applications and a small rounding margin.
MINIMUM_FREE_BYTES = RUNTIME_MEMORY_FLOOR_BYTES + 410 * 1024**2
DISPOSABLE_REDIS_URL = "redis://127.0.0.1:56379/0"


def _free_memory():
    if sys.platform == "win32":

        class Status(ctypes.Structure):
            _fields_ = [
                ("length", ctypes.c_ulong),
                ("load", ctypes.c_ulong),
                ("total", ctypes.c_ulonglong),
                ("available", ctypes.c_ulonglong),
                *[(name, ctypes.c_ulonglong) for name in ("tp", "ap", "tv", "av", "ext")],
            ]

        status = Status(length=ctypes.sizeof(Status))
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
        return status.available
    with open("/proc/meminfo", encoding="ascii") as stream:
        fields = dict(line.split(":", 1) for line in stream)
    return int(fields["MemAvailable"].split()[0]) * 1024


def _verify_redis(url):
    assert url == DISPOSABLE_REDIS_URL, "Track E requires its dedicated loopback Redis endpoint."
    with redis.Redis.from_url(url, socket_connect_timeout=2, socket_timeout=2) as cache:
        assert cache.ping()
        assert cache.info("server")["redis_version"].startswith("7.")
        assert cache.dbsize() == 0, "Track E Redis database must start empty."
        assert cache.config_get("save") == {"save": ""}
        assert cache.config_get("appendonly") == {"appendonly": "no"}
        assert cache.config_get("maxmemory") == {"maxmemory": str(64 * 1024**2)}


def _pki(directory):
    """A disposable CA and a loopback server certificate (never a production trust root)."""
    now = dt.datetime.now(dt.UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Track E synthetic CA")])
    ca = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(hours=2))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    leaf = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]))
        .issuer_name(ca_name)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(hours=2))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .add_extension(x509.ExtendedKeyUsage([x509.OID_SERVER_AUTH]), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    paths = {name: directory / f"{name}.pem" for name in ("ca", "leaf", "leaf-key")}
    paths["ca"].write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    paths["leaf"].write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    paths["leaf-key"].write_bytes(
        leaf_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return paths


class _HttpsHandler(WSGIRequestHandler):
    def get_environ(self):
        environ = super().get_environ()
        environ["HTTPS"] = "on"
        return environ

    def log_message(self, *args):
        pass


class _Backend:
    """This backend served over TLS on loopback by Django's threaded WSGI server."""

    def __init__(self, cert, key):
        from django.core.handlers.wsgi import WSGIHandler

        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert, key)
        self.server = ThreadedWSGIServer(("127.0.0.1", 0), _HttpsHandler, allow_reuse_address=False)
        self.server.daemon_threads = True
        self.server.set_app(WSGIHandler())
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.url = f"https://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(10)


def _environment():
    environment = {**os.environ}
    environment.pop("VIRTUAL_ENV", None)
    for name in list(environment):
        if name.startswith(("DJANGO_", "DATABASE_")):
            environment.pop(name)
    return environment


class _Vendor:
    """The license server's disposable HTTPS qualification host, as a child process."""

    def __init__(self, tmp_path, pki, installation_id, tenant_id, options=()):
        self.credential = tmp_path / "installation.token"
        command = [
            "uv",
            "run",
            "--locked",
            "python",
            "-m",
            "licensing.qualification_server",
            "--installation",
            str(installation_id),
            "--tenant",
            str(tenant_id),
            "--cert",
            str(pki["leaf"]),
            "--key",
            str(pki["leaf-key"]),
            "--credential-out",
            str(self.credential),
            "--seconds",
            "240",
            "--publish-test-trust",
            *options,
        ]
        self.process = subprocess.Popen(  # noqa: S603 - fixed sibling command
            command,
            cwd=LICENSE_SERVER,
            env={**_environment(), "VENDOR_TEST_DATABASE": "memory"},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.events = Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.process.stdout:
            try:
                self.events.put(json.loads(line))
            except ValueError:
                continue

    def wait(self, event, timeout=120):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                message = self.events.get(timeout=1)
            except Empty:
                if self.process.poll() is not None:
                    raise AssertionError(self.process.stderr.read()) from None
                continue
            if message["event"] == event:
                return message
        raise AssertionError(f"The vendor host did not report {event}.")

    def close(self):
        self.process.terminate()
        try:
            self.process.wait(15)
        except subprocess.TimeoutExpired:
            self.process.kill()


def _collector(mode, *, backend, credentials, pki, buffer, assignment=None, port=0, **extra):
    command = [
        "uv",
        "run",
        "--locked",
        "python",
        "-m",
        "ums_edge.qualification",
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
    ]
    if assignment:
        command += ["--assignment", assignment, "--simulate-port", str(port)]
    for name, value in extra.items():
        command += [f"--{name.replace('_', '-')}", str(value)]
    result = subprocess.run(  # noqa: S603 - fixed sibling command
        command,
        cwd=COLLECTOR,
        env=_environment(),
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-4000:]
    return json.loads(result.stdout.strip().splitlines()[-1])


def _https_json(url, pki, *, data=None, headers=None):
    context = ssl.create_default_context(cafile=str(pki["ca"]))
    request = urllib.request.Request(  # noqa: S310 - https URL built by this test
        url,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(request, context=context, timeout=20) as response:  # noqa: S310
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, None


def _free_udp_port():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _command(name, *args):
    output = StringIO()
    call_command(name, *args, stdout=output)
    return json.loads(output.getvalue())


def test_four_application_synthetic_scenario(resources, settings, tmp_path):
    if os.environ.get("UMS_QUALIFY_TRACK_E") != "1":
        pytest.skip("Opt-in synthetic four-application scenario (UMS_QUALIFY_TRACK_E=1).")
    redis_url = os.environ.get("EDGE_TEST_DISPOSABLE_REDIS_URL")
    if not redis_url:
        pytest.skip("Needs a disposable loopback Redis (EDGE_TEST_DISPOSABLE_REDIS_URL).")
    if _free_memory() < MINIMUM_FREE_BYTES:
        pytest.skip("Track E needs at least 3.40 GiB free after PostgreSQL and Redis start.")
    _verify_redis(redis_url)
    assert LICENSE_SERVER.is_dir() and COLLECTOR.is_dir()

    settings.EDGE_API_ENABLED = True
    settings.EDGE_MULTI_CONTROLLER_ENABLED = True
    settings.BMS_TELEMETRY_API_ENABLED = True
    settings.EDGE_INGESTION_REDIS_URL = redis_url
    settings.ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    pki = _pki(tmp_path)

    # Tenant, reader and catalog (platform onboarding).
    (tenant, other), (endpoint, _) = resources
    device, site, org = endpoint.device, endpoint.device.site, endpoint.device.organization
    admin = User.objects.create_superuser(email="track-e-platform@example.test")
    password = uuid4().hex + "Aa1!"
    reader = User.objects.create_user(email="track-e-reader@example.test", password=password)
    TenantMembership.objects.create(tenant=tenant, user=reader, status=MembershipStatus.ACTIVE)
    role = Role.objects.create(organization=org, code="TRACK_E_READ", name="Readings")
    role.permissions.set(
        Permission.objects.filter(
            content_type__app_label="telemetry",
            codename__in=("view_latestnumerictelemetry", "view_numerictelemetry"),
        )
    )
    OrganizationMembership.objects.create(user=reader, organization=org, site=site, role=role)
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
    installation, _ = Installation.objects.get_or_create(singleton=1)
    actor = ("--actor", str(admin.public_id), "--tenant", str(tenant.public_id))

    # 1. Vendor authority: online activation queue over verified HTTPS.
    vendor = _Vendor(tmp_path, pki, installation.public_id, tenant.public_id)
    backend = None
    try:
        ready = vendor.wait("ready")
        settings.LICENSE_VERIFICATION_KEYS = json.dumps({ready["key_id"]: ready["public_key"]})
        settings.LICENSE_TRUST_ROOT_KEYS = json.dumps(ready["trust_roots"])
        settings.LICENSE_VENDOR_QUEUE_ENDPOINT = (
            f"https://localhost:{ready['port']}/api/v1/installation/activation-requests/"
        )
        settings.LICENSE_VENDOR_CREDENTIAL_FILE = str(vendor.credential)
        # The synthetic CA is not trusted by default: verification is really on.
        with (
            override_settings(LICENSE_VENDOR_CA_FILE=""),
            pytest.raises(Exception, match="(?i)vendor activation queue"),
        ):
            _command("license_exchange", *actor, "--submit")
        settings.LICENSE_VENDOR_CA_FILE = str(pki["ca"])
        submitted = _command("license_exchange", *actor, "--submit")
        assert submitted["status"] == "PENDING"
        vendor.wait("reviewed")
        polled = _command("license_exchange", *actor, "--poll", submitted["request_id"])
        assert polled["status"] == "ISSUED" and polled["sequence"] == 1, polled
        assert _command("license_exchange", *actor, "--sync-trust")["trust_sequence"] == 1
        effective = effective_capabilities(tenant)
        assert set(effective.features) == {"bms.edge", "bms.telemetry"}
        assert effective.collector_capacity == 2

        # 2. Controller, collector and assignment (platform tooling).
        port = _free_udp_port()
        bindings = []
        for instance in (0, 1):
            binding = DeviceModelMetric.objects.create(
                device_model=device.device_model,
                metric=Metric.objects.create(
                    code=f"track_e_{instance}",
                    name=f"Track E {instance}",
                    semantic="GAUGE",
                    value_type="NUMERIC",
                ),
            )
            bindings.append(
                {
                    "object_type": 0,
                    "object_instance": instance,
                    "property_identifier": 85,
                    "name": f"Synthetic AI {instance}",
                    "metric": str(binding.public_id),
                }
            )
        manifest = tmp_path / "controller.json"
        manifest.write_text(
            json.dumps(
                {
                    "controller": {
                        "host": "127.0.0.1",
                        "port": port,
                        "device_instance": 50,
                        "timeout_ms": 1000,
                        "interval_seconds": 1,
                    },
                    "points": bindings,
                }
            ),
            encoding="utf-8",
        )
        applied = _command(
            "configure_bacnet",
            str(manifest),
            *actor,
            "--device",
            str(device.public_id),
            "--apply",
        )
        controller = BacnetController.objects.get(public_id=applied["controller"])
        credentials = tmp_path / "collector.json"
        registered = _command(
            "configure_edge",
            *actor,
            "register",
            "--site",
            str(site.public_id),
            "--name",
            "Track E gateway",
            "--credential-out",
            str(credentials),
        )
        collector = EdgeCollector.objects.get(public_id=registered["collector"])
        assignment = _command(
            "configure_edge",
            *actor,
            "publish-assignment",
            "--collector",
            str(collector.public_id),
            "--controller",
            str(controller.public_id),
        )["assignment"]

        # 3. Collector to backend over HTTPS.
        backend = _Backend(pki["leaf"], pki["leaf-key"])
        buffer = tmp_path / "collector-buffer.sqlite3"
        common = dict(backend=backend, credentials=credentials, pki=pki, buffer=buffer)
        report = _collector(
            "full", assignment=assignment, port=port, seconds=60, until_sent=2, **common
        )
        # Shared admission really ran in the disposable Redis (minute buckets expire in ~60 s).
        with redis.Redis.from_url(redis_url) as cache:
            admitted = cache.keys(f"common-ums:edge:v2:{{{tenant.public_id}}}*")
        assert admitted, "No Redis admission state was recorded for the tenant."
        health = report["assignments"][assignment]
        assert report["sender"]["sent"] >= 2, report
        assert report["sender"]["quarantined"] == 0, report
        assert health["revision"] is not None and health["last_error"] is None, report
        assert report["device"]["requests"] >= 2 and report["device"]["ignored"] == 0
        stored = NumericTelemetry.objects.filter(device=device, source_protocol="BACNET_IP")
        assert set(stored.values_list("value", flat=True)) == {20.5, 21.5}
        assert all(row.observed_tenant_id == tenant.public_id for row in stored)
        collector.refresh_from_db()
        latest_revision = collector.revisions.order_by("-number").first()
        assert latest_revision.acknowledged_at is not None

        # 4. Tenant read path used by the frontend, over HTTPS.
        status, tokens = _https_json(
            f"{backend.url}/api/v1/auth/login/",
            pki,
            data={"email": reader.email, "password": password},
        )
        assert status == 200, status
        scope = {
            "Authorization": f"Bearer {tokens['access']}",
            "X-Tenant-ID": str(tenant.public_id),
            "X-Organization-ID": str(org.public_id),
        }
        latest = f"{backend.url}/api/v1/bms/devices/{device.public_id}/latest/"
        status, body = _https_json(latest, pki, headers=scope)
        assert status == 200
        assert sorted(row["value"] for row in body["results"]) == [20.5, 21.5]
        status, _ = _https_json(latest, pki, headers={**scope, "X-Tenant-ID": str(other.public_id)})
        assert status == 403

        # 5. Revocation fails closed; the collector keeps what it could not deliver.
        held = _collector("collect-only", assignment=assignment, port=port, seconds=3, **common)
        pending = held["buffer"]["pending_batches"]
        assert pending >= 1, held

        # Real Redis enforcement over HTTPS: with a per-collector budget smaller than one
        # buffered batch, the collector's own batch is refused with 429 and Retry-After.
        with closing(sqlite3.connect(buffer)) as database:
            body = database.execute("SELECT body FROM pending ORDER BY rowid LIMIT 1").fetchone()[0]
        token = json.loads(credentials.read_text(encoding="utf-8"))["token"]
        limits = settings.EDGE_INGESTION_LIMITS
        settings.EDGE_INGESTION_LIMITS = (limits[0], 1, limits[2], limits[3])
        count = stored.count()
        limited = urllib.request.Request(  # noqa: S310 - https URL built by this test
            f"{backend.url}/api/v1/edge/v2/{collector.public_id}/batches/",
            data=body,
            headers={"Authorization": f"Edge {token}", "Content-Type": "application/json"},
        )
        context = ssl.create_default_context(cafile=str(pki["ca"]))
        with pytest.raises(urllib.error.HTTPError) as refused_batch:
            urllib.request.urlopen(limited, context=context, timeout=20)  # noqa: S310
        assert refused_batch.value.code == 429
        assert int(refused_batch.value.headers["Retry-After"]) >= 1
        assert stored.count() == count
        settings.EDGE_INGESTION_LIMITS = limits
        _command("configure_edge", *actor, "revoke", "--collector", str(collector.public_id))
        before = stored.count()
        refused = _collector("send-only", **common)
        assert refused["sender"]["state"] == "REFUSED", refused
        assert refused["buffer"]["pending_batches"] == pending
        assert refused["sender"]["sent"] == 0
        assert stored.count() == before
    finally:
        if backend:
            backend.close()
        vendor.close()
