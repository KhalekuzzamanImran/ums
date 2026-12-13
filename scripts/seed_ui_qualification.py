"""Seed the isolated browser-qualification database (UI-04) with synthetic data.

Reuses the synthetic utility customer (scenario B) manifest from the acceptance
suite so the browser exercises the same declarative configuration as the tests.
The vendor key is synthetic and supplied by the launcher; passwords come from
the environment and are never printed. Readings are written to the telemetry
tables as labelled synthetic history (no equipment is contacted).

Environment: DJANGO_SETTINGS_MODULE=config.settings.ui_qualification,
UMS_UI_VENDOR_PRIVATE_KEY (base64 Ed25519 seed), UMS_UI_PASSWORD.
"""

import base64
import json
import math
import os
import sys
import time
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

import django  # noqa: E402

django.setup()

from apps.alerts.models import AlertRule  # noqa: E402
from apps.alerts.services.numeric_evaluation import evaluate_numeric_alert  # noqa: E402
from apps.business.models import EmissionInventoryResult  # noqa: E402
from apps.business.services.emissions import calculate_emission_inventory  # noqa: E402
from apps.business.services.indicators import run_indicator  # noqa: E402
from apps.capabilities.services import publish_catalog  # noqa: E402
from apps.configuration.services.electrical_topology import configure_topology  # noqa: E402
from apps.configuration.services.onboarding import apply_onboarding  # noqa: E402
from apps.configuration.services.onboarding_activation import activate_onboarding  # noqa: E402
from apps.devices.models import Device  # noqa: E402
from apps.licensing.models import Installation, InstalledLicense  # noqa: E402
from apps.notifications.tasks import route_recent_occurrences  # noqa: E402
from apps.organizations.models import Organization  # noqa: E402
from apps.telemetry.models import NumericTelemetry  # noqa: E402
from apps.users.models import User  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from django.conf import settings  # noqa: E402
from django.utils import timezone  # noqa: E402
from tests.test_customer_scenarios import CATALOG, _reading, utility_manifest  # noqa: E402

ADMIN = "ui-admin@scenario-utility.test"
ANALYST = "analyst@scenario-utility.test"
OPERATOR = "operator@scenario-utility.test"
CALCULATOR = "calculator@scenario-utility.test"
MODULES = ["alerts", "business", "maintenance", "notifications", "utility"]


def _license(vendor, installation, tenant_id):
    now = int(timezone.now().timestamp())
    payload = json.dumps(
        {
            "version": 1,
            "algorithm": "Ed25519",
            "key_id": "synthetic",
            "license_id": str(uuid4()),
            "installation_id": str(installation.public_id),
            "tenant_id": tenant_id,
            "sequence": 1,
            "issued_at": now - 60,
            "not_before": now - 60,
            "expires_at": now + 7 * 86400,
            "modules": MODULES,
            "features": [feature for module in MODULES for feature in CATALOG[module]],
            "device_capacity": 10,
            "collector_capacity": 1,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return {
        "response": {
            "version": 1,
            "payload": base64.b64encode(payload).decode(),
            "signature": base64.b64encode(vendor.sign(payload)).decode(),
        }
    }


def _top_up(genset, boiler, refs, ownership):
    """Hourly synthetic readings: 14 days on the first run, then up to the current hour.

    Rerun (or ``--follow``) keeps the synthetic meters current, as continuous collection
    would, so period widgets ending at the current whole hour stay complete.
    """
    now = timezone.now().replace(minute=0, second=0, microsecond=0)
    seeded = 0
    energy_metric = genset.device_model.model_metrics.get(public_id=refs["energy_m"])
    last = (
        NumericTelemetry.objects.filter(device=genset, device_model_metric=energy_metric)
        .order_by("-observed_at")
        .values_list("observed_at", flat=True)
        .first()
    )
    first_run = last is None
    # Hourly synthetic history: 14 days on the first run, then a top-up to the current hour
    # so period widgets stay complete when the qualification is repeated later.
    hours = 24 * 14 if first_run else int((now - last).total_seconds() // 3600) - 1
    for hour in range(hours, -1, -1):
        at = now - timedelta(hours=hour)
        shape = 1 + 0.35 * math.sin((at.hour - 6) / 24 * 2 * math.pi)
        # The first run's final genset sample exceeds the synthetic 90 kWh alert threshold.
        energy = 96 if first_run and hour == 0 else round(60 * shape + (hour % 7), 2)
        _reading(genset, refs["energy_m"], at, energy, ownership(genset), latest=hour == 0)
        _reading(genset, refs["output_m"], at, round(energy / 8, 2), ownership(genset))
        _reading(
            boiler,
            refs["energy_m"],
            at,
            round(30 * shape + (hour % 5), 2),
            ownership(boiler),
            latest=hour == 0,
        )
        seeded += 3
    if first_run:
        _reading(
            genset,
            refs["hours_m"],
            timezone.now() - timedelta(seconds=30),
            100,
            ownership(genset),
            latest=True,
        )
    return seeded, first_run


def seed(follow=False):
    if not settings.SETTINGS_MODULE.endswith("ui_qualification"):
        raise SystemExit("Refusing to seed outside config.settings.ui_qualification.")
    database = settings.DATABASES["default"]
    # Only disposable UI databases (ums_ui_*) on the loopback qualification server.
    if (
        str(database.get("PORT")) not in {"55432", "55438"}
        or database.get("HOST") not in {"127.0.0.1", "localhost"}
        or not str(database.get("NAME", "")).startswith("ums_ui_")
    ):
        raise SystemExit("Use a disposable ums_ui_* database on qualification port 55432 or 55438.")
    password = os.environ["UMS_UI_PASSWORD"]
    vendor = Ed25519PrivateKey.from_private_bytes(
        base64.b64decode(os.environ["UMS_UI_VENDOR_PRIVATE_KEY"], validate=True)
    )
    admin = User.objects.filter(email=ADMIN).first() or User.objects.create_superuser(email=ADMIN)
    admin.set_password(password)
    admin.save(update_fields=["password"])
    installation, _ = Installation.objects.get_or_create(singleton=1)
    publish_catalog(
        {
            "modules": [{"code": module, "label": module.title()} for module in CATALOG],
            "features": [
                {
                    "code": feature,
                    "label": feature,
                    "module": module,
                    **({"dependencies": ["bms.edge"]} if feature == "bms.telemetry" else {}),
                }
                for module, features in CATALOG.items()
                for feature in features
            ],
        },
        actor=admin,
    )
    manifest = utility_manifest()
    base = apply_onboarding(
        {key: manifest[key] for key in ("schema", "tenant", "organization")}, actor=admin
    )
    if not InstalledLicense.objects.filter(tenant__public_id=base["tenant"]).exists():
        # A rerun keeps the installed license; re-signing sequence 1 is a rejected replay.
        manifest["license"] = _license(vendor, installation, base["tenant"])
    # The platform administrator edits dashboards as an organization-wide member.
    # The site operator keeps the scenario role exactly: it has no organizations.view_site or
    # view_location, and the frontend discovers its granted site through auth/me/workspaces/.
    # UI-13: the organization-wide analyst may view configured electrical topology; the
    # site operator deliberately may not, so the browser checks both outcomes.
    analyst_role = next(role for role in manifest["roles"] if role["ref"] == "analyst")
    analyst_role["permissions"] = [
        *analyst_role["permissions"],
        "configuration.view_electricalnode",
    ]
    manifest["users"].append({"ref": "ui_admin", "email": ADMIN})
    manifest["memberships"].append({"user": "@ui_admin", "role": "@analyst"})
    if settings.TENANT_INVITATIONS_API_ENABLED:
        manifest["roles"].append(
            {
                "ref": "inviter",
                "code": "UI_INVITER",
                "name": "Qualification inviter",
                "permissions": [
                    "organizations.view_organization",
                    "organizations.add_organizationmembership",
                    # UI-14 browser revocation of an activated invitee's access.
                    "organizations.view_organizationmembership",
                    "organizations.change_organizationmembership",
                    "organizations.view_userinvitation",
                    "organizations.add_userinvitation",
                    "organizations.change_userinvitation",
                ],
            }
        )
        manifest["memberships"].append({"user": "@ui_admin", "role": "@inviter"})
    # Evaluators run as a declared, password-less calculation identity with write grants.
    manifest["roles"].append(
        {
            "ref": "calculator_role",
            "code": "CALCULATOR",
            "name": "Scheduled calculation",
            "permissions": [
                "telemetry.view_numerictelemetry",
                "configuration.view_equipmentasset",
                "business.view_derivedmetric",
                "business.add_derivedmetricvalue",
                "business.view_emissioninventoryresult",
                "business.add_emissioninventoryresult",
            ],
        }
    )
    manifest["users"].append({"ref": "calculator", "email": CALCULATOR, "create": True})
    manifest["memberships"].append({"user": "@calculator", "role": "@calculator_role"})
    result = apply_onboarding(manifest, actor=admin, publish_workspace=True)
    refs = result["references"]
    if result["readiness"]["license"] != "VALID":
        raise SystemExit(f"Synthetic license did not verify: {result['readiness']['license']}")
    for email in (ANALYST, OPERATOR):
        user = User.objects.get(email=email)
        user.set_password(password)
        user.save(update_fields=["password"])

    genset = Device.objects.get(public_id=refs["genset"])
    boiler = Device.objects.get(public_id=refs["boiler"])

    def ownership(device):
        return {
            "observed_tenant_id": result["tenant"],
            "observed_organization_id": result["organization"],
            "observed_site_id": str(device.site.public_id),
            "observed_location_id": str(device.location.public_id) if device.location_id else None,
        }

    seeded, first_run = _top_up(genset, boiler, refs, ownership)
    now = timezone.now().replace(minute=0, second=0, microsecond=0)

    analyst = User.objects.get(email=ANALYST)
    activated = activate_onboarding(
        {
            "schema": "common_ums.activation.v1",
            "organization": result["organization"],
            "alerts": {
                "numeric": [
                    {
                        "ref": "high_energy",
                        "document": {
                            "code": "HIGH_ENERGY",
                            "name": "High genset energy",
                            "device": refs["genset"],
                            "metric": refs["energy_m"],
                            "severity": "WARNING",
                            "operator": "GT",
                            "threshold": "90",
                            "clear_operator": "LT",
                            "clear_threshold": "80",
                            "duration_seconds": 0,
                            "clear_duration_seconds": 0,
                        },
                    }
                ]
            },
        },
        actor=admin,
    )
    # Derived results come from the real evaluators, run for closed hours.
    calculator = User.objects.get(email=CALCULATOR)
    organization = Organization.objects.get(public_id=result["organization"])
    evaluated = (
        EmissionInventoryResult.objects.filter(inventory__public_id=refs["scope2"])
        .order_by("-period_end")
        .values_list("period_end", flat=True)
        .first()
    )
    begin = max(evaluated or now - timedelta(hours=24), now - timedelta(hours=24))
    for hour in range(int((now - begin).total_seconds() // 3600), 0, -1):
        start, end = now - timedelta(hours=hour), now - timedelta(hours=hour - 1)
        run_indicator(calculator, organization, refs["genset_intensity"], start=start, end=end)
        calculate_emission_inventory(calculator, organization, refs["scope2"], start=start, end=end)
    # UI-13: a small declarative topology for Factory A (platform configuration, idempotent).
    configure_topology(
        refs["factory_a"],
        {
            "nodes": [
                {"code": "GRID", "name": "Utility grid", "kind": "GRID"},
                {
                    "code": "GENSET",
                    "name": "Gas genset",
                    "kind": "GENERATOR",
                    "device": refs["genset"],
                    "power_metric": refs["output_m"],
                },
                {"code": "MDB", "name": "Main distribution board", "kind": "MAIN_DISTRIBUTION"},
                {"code": "LOAD", "name": "Plant load", "kind": "LOAD"},
            ],
            "connections": [
                {"upstream": "GRID", "downstream": "MDB"},
                {"upstream": "GENSET", "downstream": "MDB"},
                {"upstream": "MDB", "downstream": "LOAD"},
            ],
        },
        actor=admin,
    )
    rule = AlertRule.objects.get(organization__public_id=result["organization"], code="HIGH_ENERGY")
    if first_run:
        # Evaluated once, on the threshold-crossing sample; reruns keep the alert open.
        evaluate_numeric_alert(result["tenant"], str(rule.public_id))
        route_recent_occurrences()
    summary = {
        "tenant": result["tenant"],
        "organization": result["organization"],
        "factory_a": refs["factory_a"],
        "factory_b": refs["factory_b"],
        "genset": refs["genset"],
        "genset_asset": refs["genset_asset"],
        "energy_report": refs["energy_report"],
        "org_energy": refs["org_energy"],
        "users": {"admin": ADMIN, "analyst": analyst.email, "operator": OPERATOR},
        "readings_seeded": seeded,
        "activation_version": activated["version"],
    }
    if not follow:
        return summary
    print(json.dumps(summary), flush=True)
    while True:  # qualification-only synthetic meter; stopped with the browser run
        now = timezone.now()
        time.sleep(3600 - (now.minute * 60 + now.second) + 2)
        added, _ = _top_up(genset, boiler, refs, ownership)
        status = {"topped_up_at": timezone.now().isoformat(), "readings": added}
        print(json.dumps(status), flush=True)


if __name__ == "__main__":
    # --follow keeps the synthetic meters reporting hourly during a long browser run.
    if "--follow" in sys.argv[1:]:
        seed(follow=True)
    else:
        print(json.dumps(seed()))
