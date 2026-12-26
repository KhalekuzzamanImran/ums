"""Track E browser acceptance: the four applications driven end to end from a browser.

Opt-in (``UMS_QUALIFY_TRACK_E_BROWSER=1``). It needs the dedicated, empty loopback Redis
of the service-level Track E test (``EDGE_TEST_DISPOSABLE_REDIS_URL``), the qualification
PostgreSQL, and the sibling checkouts ``../ums-license-server``, ``../ums-edge-collector``
and ``../ums-platform-frontend`` (with ``npm ci`` and ``npx playwright install chromium``
already done). Run it in its own pytest invocation: it needs an empty Redis.

What is real here, and what is configured:

* configuration (catalog, customer, hierarchy, BMS controller and device, roles, users,
  dashboard, widgets, alert rule, report definition) is applied through the supported
  declarative mechanisms: ``publish_catalog``, ``apply_onboarding``, ``activate_onboarding``,
  ``configure_edge``;
* the license is requested, reviewed, signed, polled and imported through the vendor's
  HTTPS activation queue (``license_exchange``), with a disposable signing key; trust state
  is synchronized the same way. ``edge.modbus`` is deliberately not licensed;
* telemetry exists only because the real collector read the loopback BACnet/IP simulator
  and delivered durable batches to this backend over verified HTTPS; nothing is inserted
  into the database. The alert is evaluated by the same service the scheduler runs;
* the production frontend build (``next build`` + ``next start``) talks to this backend
  over verified HTTPS, and Playwright drives Chromium against it as an operator, an
  unauthorized member and a member of another tenant;
* after the browser phase the harness exercises replay, credential revocation and
  entitlement withdrawal, then drives the browser again to confirm what users see.

Stand-ins, stated plainly: the field device is the collector's synthetic loopback BACnet
responder; the vendor review decision is taken by the license server's qualification host.
Evidence (versions, counts, Playwright output) is written to ``UMS_TRACK_E_EVIDENCE`` when
it is set; screenshots go to ``<evidence>/screenshots``.
"""

import json
import os
import secrets
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path

import pytest
from apps.alerts.models import AlertInstance, AlertRule
from apps.alerts.services.numeric_evaluation import evaluate_numeric_alert
from apps.capabilities.effective import effective_capabilities
from apps.capabilities.services import configure_tenant, publish_catalog
from apps.configuration.services.onboarding import apply_onboarding
from apps.configuration.services.onboarding_activation import activate_onboarding
from apps.devices.models import Device, DeviceEndpoint
from apps.edge.models import EdgeCollector, EdgeReceipt
from apps.licensing.models import Installation
from apps.telemetry.models import NumericTelemetry
from apps.tenancy.models import Tenant
from apps.users.models import User
from apps.workspace.template_catalog import SCHEMA as WORKSPACE_SCHEMA

from .test_track_e_integration import (
    COLLECTOR,
    LICENSE_SERVER,
    RUNTIME_MEMORY_FLOOR_BYTES,
    WORKSPACE,
    _Backend,
    _collector,
    _command,
    _environment,
    _free_memory,
    _free_udp_port,
    _pki,
    _Vendor,
    _verify_redis,
)

pytestmark = [pytest.mark.postgres, pytest.mark.django_db(transaction=True)]

FRONTEND = WORKSPACE / "ums-platform-frontend"
ONBOARDING = "common_ums.onboarding.v1"
ACTIVATION = "common_ums.activation.v1"
# Incremental memory over the 3 GiB runtime floor (measured, not guessed, on the
# workstation): Next.js production build peaks near 1.4 GiB; the running scenario
# (in-process backend, vendor host, collector, next start, headless Chromium) stays
# under 1.1 GiB.
BUILD_HEADROOM = int(1.5 * 1024**3)
RUN_HEADROOM = int(1.2 * 1024**3)
SWITCHES = (
    "ALERT_API_ENABLED",
    "ALERT_MONITORING_ENABLED",
    "BMS_TELEMETRY_API_ENABLED",
    "DISCOVERY_API_ENABLED",
    "EDGE_API_ENABLED",
    "EDGE_MULTI_CONTROLLER_ENABLED",
    "EDGE_PROTOCOL_ASSIGNMENTS_ENABLED",
    "OPERATIONS_FEED_API_ENABLED",
    "REPORT_API_ENABLED",
    "TENANT_ADMIN_API_ENABLED",
    "TENANT_DISCOVERY_API_ENABLED",
    "TENANT_ENTITLEMENTS_API_ENABLED",
    "WORKSPACE_API_ENABLED",
)
LICENSED = {
    "modules": ["alerts", "bms"],
    "features": ["alerts.monitoring", "bms.edge", "bms.telemetry"],
}
USERS = {
    "operator": "operator@track-e.test",
    "visitor": "visitor@track-e.test",
    "foreign": "operator@track-e-foreign.test",
}
OPERATOR_PERMISSIONS = [
    "organizations.view_organization",
    "telemetry.view_latestnumerictelemetry",
    "telemetry.view_numerictelemetry",
    "alerts.view_alertinstance",
    "alerts.change_alertinstance",
    "reports.add_reportrun",
    "reports.view_reportartifact",
]


def track_e_manifest():
    """The synthetic customer: one plant, a BACnet AHU, a Modbus meter, users and views."""
    return {
        "schema": ONBOARDING,
        "tenant": {"code": "track-e-utility", "name": "Track E Utility"},
        "organization": {"code": "TRKE", "name": "Track E Plant", "timezone": "Asia/Dhaka"},
        "hierarchy": {
            "units": [{"ref": "works", "type": "CONCERN", "code": "WRK", "name": "Works"}],
            "sites": [{"ref": "plant", "code": "PL1", "name": "Plant one", "concern": "@works"}],
            "locations": [
                {
                    "ref": "hall",
                    "site": "@plant",
                    "code": "H1",
                    "name": "Hall one",
                    "type": "building",
                }
            ],
        },
        "catalog": {
            "units": [
                {
                    "code": "degc",
                    "name": "Degree Celsius",
                    "symbol": "°C",
                    "dimension": "temperature",
                }
            ],
            "device_types": [{"ref": "ahu_type", "code": "TEAHU", "name": "Air handling unit"}],
            "manufacturers": [{"ref": "maker", "code": "SYNTRKE", "name": "Synthetic Track E"}],
            "device_models": [
                {
                    "ref": "ahu_model",
                    "manufacturer": "@maker",
                    "device_type": "@ahu_type",
                    "model_number": "TE-AHU-1",
                    "name": "Synthetic AHU controller",
                }
            ],
            "metrics": [
                {
                    "code": "te_zone_temperature",
                    "name": "Zone temperature",
                    "semantic": "GAUGE",
                    "value_type": "NUMERIC",
                    "unit": "degc",
                },
                {
                    "code": "te_supply_temperature",
                    "name": "Supply temperature",
                    "semantic": "GAUGE",
                    "value_type": "NUMERIC",
                    "unit": "degc",
                },
            ],
            "measurements": [
                {
                    "ref": "zone_m",
                    "device_model": "@ahu_model",
                    "metric": "te_zone_temperature",
                    "metadata": {"alert_max_age_seconds": 900},
                },
                {
                    "ref": "supply_m",
                    "device_model": "@ahu_model",
                    "metric": "te_supply_temperature",
                    "metadata": {"alert_max_age_seconds": 900},
                },
            ],
        },
        # The Modbus meter is configured but its protocol is not licensed: it must never
        # reach a collector.
        "collection": {
            "capabilities": [{"device_model": "@ahu_model", "protocol": "MODBUS_TCP"}],
            "profiles": [
                {
                    "ref": "meter_profile",
                    "code": "TRKE_POLL",
                    "name": "Meter polling",
                    "interval_seconds": 30,
                    "measurements": ["@zone_m"],
                }
            ],
            "mappings": [
                {
                    "ref": "zone_register",
                    "protocol": "MODBUS",
                    "measurement": "@zone_m",
                    "fields": {
                        "function_code": 3,
                        "address": 100,
                        "register_count": 2,
                        "data_type": "FLOAT32",
                    },
                }
            ],
        },
        "capabilities": LICENSED,
        "roles": [
            {
                "ref": "operator",
                "code": "TRKE_OPERATOR",
                "name": "Plant operator",
                "permissions": OPERATOR_PERMISSIONS,
            },
            {
                # A member of the same organization who may not read telemetry or alerts.
                "ref": "visitor",
                "code": "TRKE_VISITOR",
                "name": "Visitor",
                "permissions": ["configuration.view_equipmentasset"],
            },
        ],
        "users": [
            {"ref": "operator_user", "email": USERS["operator"], "create": True},
            {"ref": "visitor_user", "email": USERS["visitor"], "create": True},
        ],
        "memberships": [
            {"user": "@operator_user", "role": "@operator"},
            {"user": "@visitor_user", "role": "@visitor"},
        ],
        "devices": [
            {
                "ref": "ahu",
                "code": "TE-AHU-1",
                "name": "Track E AHU",
                "site": "@plant",
                "location": "@hall",
                "model": "@ahu_model",
            },
            {
                "ref": "meter",
                "code": "TE-MTR-1",
                "name": "Track E Modbus meter",
                "site": "@plant",
                "location": "@hall",
                "model": "@ahu_model",
            },
        ],
        "protocols": [
            {
                "ref": "meter_modbus",
                "device": "@meter",
                "document": {
                    "protocol": "MODBUS_TCP",
                    "address": "192.0.2.30",
                    "port": 502,
                    "credential": None,
                    "profile": "@meter_profile",
                    "options": {
                        "unit_id": 1,
                        "timeout_seconds": 3,
                        "max_registers_per_request": 120,
                    },
                    "mappings": ["@zone_register"],
                },
            }
        ],
        "report_definitions": [
            {
                "ref": "history",
                "code": "TRKE_HISTORY",
                "name": "Track E history",
                "handler": "bms.device_history.v1",
                "formats": ["CSV"],
                "parameters": [
                    {"key": "device", "type": "STRING", "required": True},
                    {"key": "metric", "type": "STRING", "required": True},
                    {"key": "start", "type": "DATETIME", "required": True},
                    {"key": "end", "type": "DATETIME", "required": True},
                ],
            }
        ],
        "workspace": {
            "schema": WORKSPACE_SCHEMA,
            "instances": [
                {
                    "template": "environmental_bms",
                    "version": 1,
                    "code": "track_e",
                    "label": "Track E plant",
                    "widgets": [
                        {
                            "group": "device",
                            "code": "zone",
                            "label": "Zone temperature",
                            "kind": "kpi",
                            "device": "@ahu",
                            "metric": "@zone_m",
                        },
                        {
                            "group": "device",
                            "code": "supply",
                            "label": "Supply temperature",
                            "kind": "kpi",
                            "device": "@ahu",
                            "metric": "@supply_m",
                        },
                        {
                            "group": "device",
                            "code": "zone_trend",
                            "label": "Zone temperature trend",
                            "kind": "line",
                            "device": "@ahu",
                            "metric": "@zone_m",
                        },
                        {
                            "group": "operations",
                            "code": "alarms",
                            "label": "Active alarms",
                            "kind": "active_alerts",
                            "filters": {"lookback_hours": 24},
                        },
                    ],
                }
            ],
        },
    }


def foreign_manifest():
    """Another customer of the same installation, with a full operator of its own."""
    return {
        "schema": ONBOARDING,
        "tenant": {"code": "track-e-foreign", "name": "Track E Foreign"},
        "organization": {"code": "TRKF", "name": "Foreign Works"},
        "hierarchy": {
            "units": [{"ref": "unit", "type": "CONCERN", "code": "FW", "name": "Foreign"}],
            "sites": [{"ref": "site", "code": "FS1", "name": "Foreign site", "concern": "@unit"}],
        },
        "roles": [
            {
                "ref": "operator",
                "code": "TRKF_OPERATOR",
                "name": "Foreign operator",
                "permissions": OPERATOR_PERMISSIONS,
            }
        ],
        "users": [{"ref": "foreign_user", "email": USERS["foreign"], "create": True}],
        "memberships": [{"user": "@foreign_user", "role": "@operator"}],
    }


def _revision(path):
    result = subprocess.run(  # noqa: S603 - fixed git query
        ["git", "-C", str(path), "rev-parse", "HEAD"],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    dirty = subprocess.run(  # noqa: S603 - fixed git query
        ["git", "-C", str(path), "status", "--porcelain", "--untracked-files=no"],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    return {"revision": result.stdout.strip(), "modified": dirty.stdout.split()[1::2]}


def _node():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for the browser phase.")
    return node


def _stop(process):
    """Stop a process this harness started, with its children (Next.js forks workers)."""
    if process.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(  # noqa: S603 - our own child's process tree
            ["taskkill", "/T", "/F", "/PID", str(process.pid)],  # noqa: S607
            capture_output=True,
            check=False,
        )
    else:
        process.terminate()
    try:
        process.wait(20)
    except subprocess.TimeoutExpired:
        process.kill()


class _Frontend:
    """The frontend production server, connected to this backend over verified HTTPS."""

    def __init__(self, backend, pki, log):
        with closing(socket.socket()) as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.log = log.open("w", encoding="utf-8")
        environment = {
            **_environment(),
            "UMS_BACKEND_URL": backend.url,
            "NODE_EXTRA_CA_CERTS": str(pki["ca"]),
            "NODE_ENV": "production",
            "NEXT_TELEMETRY_DISABLED": "1",
        }
        self.process = subprocess.Popen(  # noqa: S603 - fixed sibling command
            [
                _node(),
                str(FRONTEND / "node_modules" / "next" / "dist" / "bin" / "next"),
                "start",
                "-p",
                str(self.port),
                "-H",
                "127.0.0.1",
            ],
            cwd=FRONTEND,
            env=environment,
            stdout=self.log,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + 90
        while True:
            try:
                with urllib.request.urlopen(f"{self.url}/login", timeout=5) as response:  # noqa: S310
                    if response.status == 200:
                        break
            except (OSError, urllib.error.URLError):
                pass
            if self.process.poll() is not None or time.monotonic() > deadline:
                self.close()
                raise AssertionError(f"The frontend did not start: see {log}.")
            time.sleep(1)

    def close(self):
        _stop(self.process)
        self.log.close()


def _playwright(phase, *, frontend, seed, password, evidence):
    """Run one tagged phase of e2e/track-e.spec.ts on the desktop project; fail on failure."""
    report = evidence / f"playwright-{phase}.log"
    environment = {
        **_environment(),
        "PLAYWRIGHT_BASE_URL": frontend.url,
        "UMS_TRACK_E_SEED": str(seed),
        "UMS_TRACK_E_PASSWORD": password,
        "UMS_UI_ARTIFACTS": str(evidence / "screenshots"),
        "PLAYWRIGHT_HTML_REPORT": str(evidence / f"playwright-{phase}-html"),
    }
    result = subprocess.run(  # noqa: S603 - fixed sibling command
        [
            _node(),
            str(FRONTEND / "node_modules" / "@playwright" / "test" / "cli.js"),
            "test",
            "e2e/track-e.spec.ts",
            "--project=desktop",
            "--grep",
            f"@{phase}",
            "--reporter=list",
            "--output",
            str(evidence / f"playwright-{phase}-results"),
        ],
        cwd=FRONTEND,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=900,
        check=False,
    )
    report.write_text(result.stdout + result.stderr, encoding="utf-8")
    assert result.returncode == 0, (
        f"Browser phase {phase} failed: see {report}.\n{result.stdout[-3000:]}"
    )
    return [line.strip() for line in result.stdout.splitlines() if line.strip()][-3:]


def _until_next_hour():
    return 3600 - time.time() % 3600


def _post_batch(backend, pki, collector, token, body):
    request = urllib.request.Request(  # noqa: S310 - https URL built by this test
        f"{backend.url}/api/v1/edge/v2/{collector.public_id}/batches/",
        data=body,
        headers={"Authorization": f"Edge {token}", "Content-Type": "application/json"},
    )
    context = ssl.create_default_context(cafile=str(pki["ca"]))
    with urllib.request.urlopen(request, context=context, timeout=30) as response:  # noqa: S310
        return response.status, json.loads(response.read())


def test_browser_drives_the_four_applications(settings, tmp_path):
    if os.environ.get("UMS_QUALIFY_TRACK_E_BROWSER") != "1":
        pytest.skip("Opt-in browser Track E scenario (UMS_QUALIFY_TRACK_E_BROWSER=1).")
    redis_url = os.environ.get("EDGE_TEST_DISPOSABLE_REDIS_URL")
    if not redis_url:
        pytest.skip("Needs a disposable loopback Redis (EDGE_TEST_DISPOSABLE_REDIS_URL).")
    for path in (LICENSE_SERVER, COLLECTOR, FRONTEND / "node_modules" / "next"):
        if not path.exists():
            pytest.skip(f"Browser Track E needs {path}.")
    _verify_redis(redis_url)
    evidence = Path(os.environ.get("UMS_TRACK_E_EVIDENCE") or tmp_path / "evidence")
    evidence.mkdir(parents=True, exist_ok=True)
    record = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "applications": {
            name: _revision(WORKSPACE / name)
            for name in ("common-ums", "ums-license-server", "ums-edge-collector")
        }
        | {"ums-platform-frontend": _revision(FRONTEND)},
        "free_memory_bytes": {"start": _free_memory()},
    }

    # 0. The frontend production build of the checked-out source (opt out only to reuse a
    #    build made from the same revision, which the evidence then records as such).
    if os.environ.get("UMS_TRACK_E_FRONTEND_BUILD", "1") != "0":
        if _free_memory() < RUNTIME_MEMORY_FLOOR_BYTES + BUILD_HEADROOM:
            pytest.skip("The frontend build needs 1.5 GiB above the 3 GiB runtime floor.")
        built = subprocess.run(  # noqa: S603 - fixed sibling command
            [_node(), str(FRONTEND / "node_modules" / "next" / "dist" / "bin" / "next"), "build"],
            cwd=FRONTEND,
            env={**_environment(), "NEXT_TELEMETRY_DISABLED": "1"},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=900,
            check=False,
        )
        (evidence / "next-build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
        assert built.returncode == 0, "next build failed: see next-build.log."
        record["frontend_build"] = "built from the checked-out source"
    else:
        record["frontend_build"] = "reused existing .next build (UMS_TRACK_E_FRONTEND_BUILD=0)"
    record["frontend_build_id"] = (FRONTEND / ".next" / "BUILD_ID").read_text().strip()
    if _free_memory() < RUNTIME_MEMORY_FLOOR_BYTES + RUN_HEADROOM:
        pytest.skip("The browser scenario needs 1.2 GiB above the 3 GiB runtime floor.")

    for name in SWITCHES:
        setattr(settings, name, True)
    settings.EDGE_INGESTION_REDIS_URL = redis_url
    settings.ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    settings.REPORT_STORAGE_ROOT = tmp_path / "reports"
    pki = _pki(tmp_path)
    password = secrets.token_urlsafe(18) + "Aa1!"

    # 1. Platform catalog and the two synthetic customers' tenants (declarative).
    admin = User.objects.create_superuser(email="track-e-browser-platform@example.test")
    publish_catalog(
        {
            "modules": [
                {"code": "bms", "label": "Monitoring"},
                {"code": "alerts", "label": "Alerts"},
            ],
            "features": [
                {"code": "bms.edge", "label": "Collectors", "module": "bms"},
                {
                    "code": "bms.telemetry",
                    "label": "Readings",
                    "module": "bms",
                    "dependencies": ["bms.edge"],
                },
                {"code": "alerts.monitoring", "label": "Alert monitoring", "module": "alerts"},
            ],
        },
        actor=admin,
    )
    manifest = track_e_manifest()
    base = apply_onboarding(
        {key: manifest[key] for key in ("schema", "tenant", "organization")}, actor=admin
    )
    tenant_id = base["tenant"]
    installation, _ = Installation.objects.get_or_create(singleton=1)
    actor = ("--actor", str(admin.public_id), "--tenant", str(tenant_id))

    vendor = _Vendor(
        tmp_path,
        pki,
        installation.public_id,
        tenant_id,
        options=(
            "--modules",
            ",".join(LICENSED["modules"]),
            "--features",
            ",".join(LICENSED["features"]),
            # Valid for the whole run, including the wait for a closed reporting hour;
            # the vendor host's default (one hour) would put the tenant into grace.
            "--license-seconds",
            "14400",
        ),
    )
    backend = frontend = None
    try:
        # 2. Signed license issued by the vendor authority and imported over verified HTTPS.
        ready = vendor.wait("ready")
        settings.LICENSE_VERIFICATION_KEYS = json.dumps({ready["key_id"]: ready["public_key"]})
        settings.LICENSE_TRUST_ROOT_KEYS = json.dumps(ready["trust_roots"])
        settings.LICENSE_VENDOR_QUEUE_ENDPOINT = (
            f"https://localhost:{ready['port']}/api/v1/installation/activation-requests/"
        )
        settings.LICENSE_VENDOR_CREDENTIAL_FILE = str(vendor.credential)
        settings.LICENSE_VENDOR_CA_FILE = str(pki["ca"])
        submitted = _command("license_exchange", *actor, "--submit")
        assert submitted["status"] == "PENDING", submitted
        vendor.wait("reviewed")
        polled = _command("license_exchange", *actor, "--poll", submitted["request_id"])
        assert polled["status"] == "ISSUED", polled
        assert _command("license_exchange", *actor, "--sync-trust")["trust_sequence"] == 1
        vendor.close()

        # 3. The customer's configuration, published workspace and second customer.
        result = apply_onboarding(manifest, actor=admin, publish_workspace=True)
        assert result["readiness"]["license"] == "VALID", result["readiness"]
        refs = result["references"]
        foreign = apply_onboarding(foreign_manifest(), actor=admin)
        for email in USERS.values():
            user = User.objects.get(email=email)
            user.set_password(password)
            user.save(update_fields=["password"])
        tenant = Tenant.objects.get(public_id=tenant_id)
        effective = effective_capabilities(tenant)
        assert set(effective.features) == set(LICENSED["features"]), effective.features
        record["license"] = {
            "request": submitted["request_id"],
            "sequence": polled["sequence"],
            "features": sorted(effective.features),
        }

        # 4. Collector registration; the unlicensed protocol never reaches it.
        credentials = tmp_path / "collector.json"
        registered = _command(
            "configure_edge",
            *actor,
            "register",
            "--site",
            refs["plant"],
            "--name",
            "Track E browser gateway",
            "--credential-out",
            str(credentials),
        )
        collector = EdgeCollector.objects.get(public_id=registered["collector"])
        meter_endpoint = DeviceEndpoint.objects.get(public_id=refs["meter_modbus"])
        with pytest.raises(Exception, match="(?i)entitlement"):
            _command(
                "configure_edge",
                *actor,
                "publish-endpoint",
                "--collector",
                str(collector.public_id),
                "--endpoint",
                str(meter_endpoint.public_id),
            )
        port = _free_udp_port()
        # The BMS controller and its points, applied with the platform's BACnet tooling;
        # the controller address is the collector's loopback simulator.
        controller_manifest = tmp_path / "controller.json"
        controller_manifest.write_text(
            json.dumps(
                {
                    "controller": {
                        "host": "127.0.0.1",
                        "port": port,
                        "device_instance": 50,
                        "timeout_ms": 1000,
                        "interval_seconds": 1,
                    },
                    "points": [
                        {
                            "object_type": 0,
                            "object_instance": 0,
                            "property_identifier": 85,
                            "name": "Zone temperature",
                            "metric": refs["zone_m"],
                        },
                        {
                            "object_type": 0,
                            "object_instance": 1,
                            "property_identifier": 85,
                            "name": "Supply temperature",
                            "metric": refs["supply_m"],
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        applied = _command(
            "configure_bacnet",
            str(controller_manifest),
            *actor,
            "--device",
            refs["ahu"],
            "--apply",
        )
        assignment = _command(
            "configure_edge",
            *actor,
            "publish-assignment",
            "--collector",
            str(collector.public_id),
            "--controller",
            applied["controller"],
        )["assignment"]

        # 5. Simulator readings delivered by the real collector over verified HTTPS.
        # Reports cover closed whole hours (the frontend's period ends at the last whole
        # hour), so delivery is timed to land shortly before an hour boundary and the
        # browser phase starts after it. Readings keep the collector's own timestamps.
        if _until_next_hour() > 300:
            time.sleep(_until_next_hour() - 300)
        record["delivery_hour_alignment"] = {"seconds_before_hour": round(_until_next_hour())}
        backend = _Backend(pki["leaf"], pki["leaf-key"])
        buffer = tmp_path / "collector-buffer.sqlite3"
        common = dict(backend=backend, credentials=credentials, pki=pki, buffer=buffer)
        delivered = _collector(
            "full", assignment=assignment, port=port, seconds=60, until_sent=2, **common
        )
        assert delivered["sender"]["sent"] >= 2 and delivered["sender"]["quarantined"] == 0
        assert delivered["assignments"][assignment]["revision"] is not None
        device = Device.objects.get(public_id=refs["ahu"])
        stored = NumericTelemetry.objects.filter(device=device, source_protocol="BACNET_IP")
        assert set(stored.values_list("value", flat=True)) == {20.5, 21.5}
        collector.refresh_from_db()
        assert collector.revisions.order_by("-number").first().acknowledged_at is not None

        # 6. Alert rule (activation document) evaluated by the scheduler's service.
        activate_onboarding(
            {
                "schema": ACTIVATION,
                "organization": result["organization"],
                "alerts": {
                    "numeric": [
                        {
                            "ref": "supply_high",
                            "document": {
                                "code": "TRKE_SUPPLY_HIGH",
                                "name": "Supply temperature high",
                                "device": refs["ahu"],
                                "metric": refs["supply_m"],
                                "severity": "WARNING",
                                "operator": "GT",
                                "threshold": "21",
                                "clear_operator": "LT",
                                "clear_threshold": "20",
                                "duration_seconds": 0,
                                "clear_duration_seconds": 0,
                            },
                        }
                    ]
                },
            },
            actor=admin,
        )
        rule = AlertRule.objects.get(
            organization__public_id=result["organization"], code="TRKE_SUPPLY_HIGH"
        )
        evaluate_numeric_alert(tenant_id, str(rule.public_id))
        alert = AlertInstance.objects.get(rule=rule)
        assert alert.status == "OPEN", alert.status

        # 7. Browser, phase "live": operator, unauthorized member and foreign tenant.
        assert _until_next_hour() > 30, "Delivery did not finish before the hour boundary."
        time.sleep(_until_next_hour() + 5)
        seed = evidence / "track-e-seed.json"
        seed.write_text(
            json.dumps(
                {
                    "tenant": tenant_id,
                    "organization": result["organization"],
                    "organization_name": "Track E Plant",
                    "foreign_tenant": foreign["tenant"],
                    "foreign_organization": foreign["organization"],
                    "foreign_organization_name": "Foreign Works",
                    "device": refs["ahu"],
                    "device_name": "Track E AHU",
                    "zone_metric": refs["zone_m"],
                    "supply_metric": refs["supply_m"],
                    "dashboard": "track_e",
                    "report": "Track E history",
                    "alert": "Supply temperature high",
                    "alert_id": str(alert.public_id),
                    "users": USERS,
                }
            ),
            encoding="utf-8",
        )
        frontend = _Frontend(backend, pki, evidence / "next-start.log")
        record["free_memory_bytes"]["browser_live"] = _free_memory()
        record["browser_live_passed"] = _playwright(
            "live", frontend=frontend, seed=seed, password=password, evidence=evidence
        )
        alert.refresh_from_db()
        assert alert.acknowledged_at is not None, "The browser acknowledgment was not stored."
        assert alert.acknowledged_by == User.objects.get(email=USERS["operator"])

        # 8. Replay: a buffered batch delivered twice is stored once.
        held = _collector("collect-only", assignment=assignment, port=port, seconds=3, **common)
        assert held["buffer"]["pending_batches"] >= 1, held
        with closing(sqlite3.connect(buffer)) as database:
            body = database.execute("SELECT body FROM pending ORDER BY rowid LIMIT 1").fetchone()[0]
        token = json.loads(credentials.read_text(encoding="utf-8"))["token"]
        batch_id = json.loads(body)["batch_id"]
        # The batch reaches the backend first by a direct HTTPS submission; then the
        # collector, which never saw that acknowledgment, delivers its buffer again.
        status, first = _post_batch(backend, pki, collector, token, body)
        assert status == 200 and first["inserted"] >= 1, first
        replayed = _collector("send-only", **common)
        assert replayed["sender"]["quarantined"] == 0, replayed
        assert replayed["buffer"]["pending_batches"] == 0, replayed
        assert EdgeReceipt.objects.filter(collector=collector, batch_id=batch_id).count() == 1
        after_replay = stored.count()
        status, again = _post_batch(backend, pki, collector, token, body)
        assert status == 200 and again == first, (first, again)
        assert stored.count() == after_replay
        # Every stored reading is accounted for by exactly one acknowledged receipt.
        acknowledged = sum(
            receipt.acknowledgment["inserted"]
            for receipt in EdgeReceipt.objects.filter(collector=collector)
        )
        assert acknowledged == after_replay, (acknowledged, after_replay)
        record["replay"] = {
            "batch": batch_id,
            "inserted": first["inserted"],
            "stored": after_replay,
        }

        # 9. Credential revocation fails closed; the collector keeps what it holds.
        held = _collector("collect-only", assignment=assignment, port=port, seconds=3, **common)
        pending = held["buffer"]["pending_batches"]
        assert pending >= 1, held
        _command("configure_edge", *actor, "revoke", "--collector", str(collector.public_id))
        before = stored.count()
        refused = _collector("send-only", **common)
        assert refused["sender"]["state"] == "REFUSED", refused
        assert refused["buffer"]["pending_batches"] == pending
        assert stored.count() == before
        record["revocation"] = {"pending_retained": pending, "stored": before}

        # 10. Entitlement withdrawal: the tenant turns BMS collection and readings off.
        configure_tenant(tenant_id, actor=admin, modules=["alerts"], features=["alerts.monitoring"])
        assert "bms.telemetry" not in effective_capabilities(tenant).features
        record["browser_withdrawn_passed"] = _playwright(
            "withdrawn", frontend=frontend, seed=seed, password=password, evidence=evidence
        )
        record["telemetry_rows"] = stored.count()
        record["free_memory_bytes"]["end"] = _free_memory()
        record["passed"] = True
    finally:
        if frontend:
            frontend.close()
        if backend:
            backend.close()
        vendor.close()
        (evidence / "track-e-browser.json").write_text(
            json.dumps(record, indent=2, default=str), encoding="utf-8"
        )
