import copy
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import StringIO
from uuid import uuid4

import pytest
from apps.capabilities.services import publish_catalog
from apps.configuration.models import EquipmentAsset, OnboardingRevision
from apps.configuration.services.onboarding import (
    SCHEMA,
    OnboardingConflict,
    apply_onboarding,
    export_onboarding,
    onboarding_history,
    preview_onboarding,
)
from apps.devices.models import Device
from apps.licensing.entitlements import LicenseEvaluation
from apps.licensing.verification import VerifiedLicense
from apps.organizations.models import Location, OrganizationMembership
from apps.telemetry.models import NumericTelemetry
from apps.tenancy.models import Tenant
from apps.users.models import User
from apps.workspace.template_catalog import SCHEMA as WORKSPACE_SCHEMA
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from rest_framework.test import APIClient

FEATURES = [
    "utility.consumption",
    "utility.production",
    "utility.equipment",
    "business.derived_calculation",
]
MODULES = ["business", "utility"]
START = datetime(2025, 1, 1, tzinfo=UTC)


def utility_manifest():
    """A complete synthetic utility customer declared without Python changes."""
    incremental = {"incremental": {"interval_seconds": 3600}}
    return {
        "schema": SCHEMA,
        "tenant": {"code": "synthetic-utility", "name": "Synthetic Utility Co"},
        "organization": {"code": "SYNUTIL", "name": "Synthetic Utility", "timezone": "Asia/Dhaka"},
        "hierarchy": {
            "units": [
                {"ref": "group", "type": "GROUP", "code": "G1", "name": "Group"},
                {
                    "ref": "concern",
                    "type": "CONCERN",
                    "code": "C1",
                    "name": "Concern",
                    "parent": "@group",
                },
            ],
            "sites": [{"ref": "factory", "code": "F1", "name": "Factory", "concern": "@concern"}],
            "locations": [
                {
                    "ref": "building",
                    "site": "@factory",
                    "code": "B1",
                    "name": "Building 1",
                    "type": "building",
                },
                {
                    "ref": "floor",
                    "site": "@factory",
                    "parent": "@building",
                    "code": "L1",
                    "name": "Level 1",
                    "type": "floor",
                },
            ],
        },
        "catalog": {
            "units": [
                {"code": "kwh", "name": "Kilowatt-hour", "symbol": "kWh", "dimension": "energy"},
                {"code": "kg", "name": "Kilogram", "symbol": "kg", "dimension": "mass"},
                {"code": "kwh/kg", "name": "Energy intensity", "symbol": "kWh/kg"},
            ],
            "device_types": [{"ref": "meter_type", "code": "METER", "name": "Meter"}],
            "manufacturers": [{"ref": "maker", "code": "SYNTH", "name": "Synthetic"}],
            "device_models": [
                {
                    "ref": "meter_model",
                    "manufacturer": "@maker",
                    "device_type": "@meter_type",
                    "model_number": "SM-1",
                    "name": "Synthetic meter",
                }
            ],
            "metrics": [
                {
                    "code": "energy",
                    "name": "Energy",
                    "semantic": "INCREMENTAL",
                    "value_type": "NUMERIC",
                    "unit": "kwh",
                },
                {
                    "code": "output",
                    "name": "Output",
                    "semantic": "INCREMENTAL",
                    "value_type": "NUMERIC",
                    "unit": "kg",
                },
            ],
            "measurements": [
                {
                    "ref": "energy_m",
                    "device_model": "@meter_model",
                    "metric": "energy",
                    "metadata": {"utility_role": "consumption", **incremental},
                },
                {
                    "ref": "output_m",
                    "device_model": "@meter_model",
                    "metric": "output",
                    "metadata": {"utility_role": "production", **incremental},
                },
            ],
        },
        "capabilities": {"modules": MODULES, "features": FEATURES},
        "roles": [
            {
                "ref": "operator",
                "code": "OPERATOR",
                "name": "Floor operator",
                "permissions": [
                    "telemetry.view_numerictelemetry",
                    "configuration.view_equipmentasset",
                ],
            }
        ],
        "users": [{"ref": "reader", "email": "floor-operator@synthetic.test", "create": True}],
        "memberships": [
            {"user": "@reader", "role": "@operator", "scope": "location", "target": "@floor"}
        ],
        "equipment_catalog": {
            "utilities": ["ELECTRICITY"],
            "templates": [
                {
                    "code": "GEN-METER",
                    "name": "Metered generator",
                    "kind": "GAS_GENERATOR",
                    "device_model": "@meter_model",
                    "profile": None,
                    "roles": {
                        "energy": {"required": True, "semantic": "INCREMENTAL", "unit": "kwh"},
                        "output": {"required": True, "semantic": "INCREMENTAL", "unit": "kg"},
                    },
                }
            ],
        },
        "devices": [
            {
                "ref": "genset",
                "code": "GEN1",
                "name": "Gas genset 1",
                "site": "@factory",
                "location": "@floor",
                "model": "@meter_model",
            }
        ],
        "equipment": [
            {
                "ref": "genset_asset",
                "document": {
                    "device": "@genset",
                    "template": "@template_gen_meter",
                    "system": {
                        "code": "power",
                        "name": "Power house",
                        "utility": "@utility_electricity",
                        "location": "@floor",
                    },
                    "measurements": {
                        "energy": {"device": "@genset", "metric": "@energy_m"},
                        "output": {"device": "@genset", "metric": "@output_m"},
                    },
                },
            }
        ],
        "indicators": [
            {
                "ref": "intensity",
                "document": {
                    "code": "intensity",
                    "name": "Energy intensity",
                    "unit": "kwh/kg",
                    "expression": "energy / output",
                    "valid_from": START.isoformat(),
                    "inputs": {
                        "energy": {"asset": "@genset_asset", "role": "energy"},
                        "output": {"asset": "@genset_asset", "role": "output"},
                    },
                },
            }
        ],
        "rollups": [
            {
                "ref": "energy_rollup",
                "document": {
                    "code": "site_energy",
                    "utility": "@utility_electricity",
                    "operation": "consumption",
                    "unit": "kwh",
                    "scope": {"kind": "site", "id": "@factory"},
                    "meters": [
                        {"boundary": ["genset"], "device": "@genset", "metric": "@energy_m"}
                    ],
                },
            }
        ],
        "workspace": {
            "schema": WORKSPACE_SCHEMA,
            "instances": [
                {
                    "template": "electricity",
                    "version": 1,
                    "code": "electricity",
                    "label": "Electricity",
                    "widgets": [
                        {
                            "group": "device",
                            "code": "genset_energy",
                            "label": "Genset energy",
                            "kind": "consumption",
                            "device": "@genset",
                            "metric": "@energy_m",
                        },
                        {
                            "group": "equipment",
                            "code": "genset_intensity",
                            "label": "Genset intensity",
                            "kind": "intensity",
                            "asset": "@genset_asset",
                            "consumption_role": "energy",
                            "production_role": "output",
                        },
                    ],
                }
            ],
        },
    }


@pytest.fixture
def platform(db, settings, monkeypatch):
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    admin = User.objects.create_superuser(email="platform-admin@example.test")
    publish_catalog(
        {
            "modules": [{"code": module, "label": module} for module in MODULES],
            "features": [
                {"code": feature, "label": feature, "module": feature.split(".")[0]}
                for feature in FEATURES
            ],
        },
        actor=admin,
    )

    def evaluation(tenant):
        license = VerifiedLicense(
            license_id=uuid4(),
            tenant_id=tenant.public_id,
            sequence=1,
            issued_at=0,
            not_before=0,
            expires_at=3600,
            modules=frozenset(MODULES),
            features=frozenset(FEATURES),
            device_capacity=10,
            collector_capacity=0,
        )
        return LicenseEvaluation("VALID", license)

    monkeypatch.setattr("apps.capabilities.effective.evaluate_license", evaluation)
    monkeypatch.setattr("apps.configuration.services.onboarding.evaluate_license", evaluation)
    return admin


@pytest.mark.postgres
@pytest.mark.django_db
def test_onboarding_preview_apply_reapply_conflict_and_export(platform, settings, tmp_path):
    admin = platform
    manifest = utility_manifest()

    preview = preview_onboarding(manifest, actor=admin)
    assert preview["preview"] is True and preview["revision"] is None
    assert {action["action"] for action in preview["actions"]} >= {"CREATED", "APPLIED"}
    assert "genset_asset" in preview["references"]
    assert not Tenant.objects.filter(code="synthetic-utility").exists(), "Preview must roll back."

    with pytest.raises(PermissionDenied):
        apply_onboarding(manifest, actor=User.objects.create_user(email="nobody@example.test"))

    applied = apply_onboarding(manifest, actor=admin)
    assert applied["created"] is True and applied["version"] == 1
    tenant = Tenant.objects.get(code="synthetic-utility")
    floor = Location.objects.get(public_id=applied["references"]["floor"])
    assert floor.parent_location.code == "B1" and floor.location_type == "floor"
    reader = User.objects.get(email="floor-operator@synthetic.test")
    assert not reader.has_usable_password()
    assert OrganizationMembership.objects.get(user=reader).location == floor
    readiness = applied["readiness"]
    assert readiness["license"] == "VALID" and readiness["collection_active"] is False
    assert set(FEATURES) <= set(readiness["effective_features"])
    (equipment,) = readiness["equipment"]
    assert equipment["configured"] is False
    assert set(equipment["roles"].values()) == {"COLLECTION_UNCONFIGURED"}
    assert readiness["workspace"] == {
        "version": 1,
        "published": False,
        "templates": readiness["workspace"]["templates"],
    }

    # Unchanged reapplication creates nothing and records no new revision.
    again = apply_onboarding(manifest, actor=admin)
    assert again["created"] is False and again["version"] == 1
    assert "CREATED" not in {action["action"] for action in again["actions"]}
    assert OnboardingRevision.objects.count() == 1
    assert Device.objects.filter(organization__tenant=tenant).count() == 1
    assert EquipmentAsset.objects.count() == 1

    # Explicit workspace publication is a separate, recorded decision.
    published = apply_onboarding(manifest, actor=admin, publish_workspace=True)
    assert published["readiness"]["workspace"]["published"] is True

    # A conflicting declaration aborts the whole manifest atomically.
    conflicting = copy.deepcopy(manifest)
    conflicting["hierarchy"]["locations"].append(
        {"ref": "annex", "site": "@factory", "code": "B2", "name": "Annex"}
    )
    conflicting["devices"][0]["name"] = "Renamed genset"
    with pytest.raises(OnboardingConflict, match="name"):
        apply_onboarding(conflicting, actor=admin)
    assert not Location.objects.filter(code="B2").exists()

    for broken, message in (
        ({**manifest, "schema": "v0"}, "schema"),
        ({**manifest, "unexpected": {}}, "Unknown sections"),
        ({**manifest, "users": [{"email": "x@example.test", "password": "x"}]}, "secrets"),
        ({**manifest, "devices": [{**manifest["devices"][0], "site": "@missing"}]}, "Unknown"),
        ({**manifest, "users": [{"email": "ghost@example.test"}]}, "does not exist"),
    ):
        with pytest.raises(ValueError, match=message):
            preview_onboarding(broken, actor=admin)

    exported = export_onboarding(applied["organization"], actor=admin)
    assert exported["manifest"] == manifest and exported["version"] == 2
    assert exported["references"]["genset"] == applied["references"]["genset"]
    history = onboarding_history(applied["organization"], actor=admin)
    assert [entry["version"] for entry in history] == [2, 1]

    # The onboarded configuration works through the primary router for a floor-scoped user.
    settings.WORKSPACE_API_ENABLED = True
    settings.UTILITY_ANALYTICS_API_ENABLED = True
    settings.EQUIPMENT_API_ENABLED = True
    genset = Device.objects.get(public_id=applied["references"]["genset"])
    organization = genset.organization
    for row_id, (ref, value) in enumerate((("energy_m", 96), ("output_m", 12)), 1):
        NumericTelemetry.objects.create(
            id=row_id,
            device=genset,
            device_model_metric_id=genset.device_model.model_metrics.get(
                public_id=applied["references"][ref]
            ).pk,
            observed_at=START + timedelta(hours=1),
            value=value,
            quality="GOOD",
            source_protocol="MODBUS_TCP",
            event_key=ref,
            ingestion_batch_id=1,
            observed_tenant_id=tenant.public_id,
            observed_organization_id=organization.public_id,
            observed_site_id=genset.site.public_id,
            observed_location_id=floor.public_id,
        )
    client = APIClient()
    client.force_authenticate(reader)
    headers = {
        "HTTP_X_TENANT_ID": str(tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(organization.public_id),
        "HTTP_X_SITE_ID": str(genset.site.public_id),
        "HTTP_X_LOCATION_ID": str(floor.public_id),
    }
    period = {"start": START.isoformat(), "end": (START + timedelta(hours=1)).isoformat()}
    energy = client.get(
        "/api/v1/workspace/dashboards/electricity/widgets/genset_energy/", period, **headers
    )
    assert energy.status_code == 200, energy.json()
    assert Decimal(energy.json()["quantity"]) == 96
    intensity = client.get(
        "/api/v1/workspace/equipment-analytics-dashboards/electricity/widgets/genset_intensity/",
        period,
        **headers,
    )
    assert intensity.status_code == 200, intensity.json()
    assert Decimal(intensity.json()["value"]) == 8
    other = Tenant.objects.create(code="other-tenant", name="Other")
    assert (
        client.get(
            "/api/v1/workspace/dashboards/", **{**headers, "HTTP_X_TENANT_ID": str(other.public_id)}
        ).status_code
        == 403
    )

    path = tmp_path / "onboarding.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    actor = ("--actor", str(admin.public_id))
    out = StringIO()
    call_command("configure_onboarding", str(path), *actor, stdout=out)
    assert json.loads(out.getvalue())["preview"] is True
    out = StringIO()
    call_command("configure_onboarding", str(path), "--apply", *actor, stdout=out)
    assert json.loads(out.getvalue())["created"] is False
    out = StringIO()
    organization_args = ("--organization", applied["organization"])
    call_command("configure_onboarding", "--export", *actor, *organization_args, stdout=out)
    assert json.loads(out.getvalue())["version"] == 2

    # Platform-superuser API mirrors the command and refuses ordinary users.
    assert (
        client.post(
            "/api/v1/onboarding/preview/", {"manifest": manifest}, format="json"
        ).status_code
        == 403
    )
    platform_client = APIClient()
    platform_client.force_authenticate(admin)
    response = platform_client.post(
        "/api/v1/onboarding/preview/", {"manifest": manifest}, format="json"
    )
    assert response.status_code == 200 and response.json()["preview"] is True
    response = platform_client.post(
        "/api/v1/onboarding/apply/", {"manifest": manifest}, format="json"
    )
    assert response.status_code == 200 and response.json()["created"] is False
    invalid = platform_client.post(
        "/api/v1/onboarding/preview/", {"manifest": {**manifest, "schema": "v0"}}, format="json"
    )
    assert invalid.status_code == 400
    base = f"/api/v1/onboarding/organizations/{applied['organization']}/"
    assert platform_client.get(base + "export/").json()["checksum"] == exported["checksum"]
    assert [entry["version"] for entry in platform_client.get(base + "history/").json()] == [2, 1]
    missing = f"/api/v1/onboarding/organizations/{uuid4()}/export/"
    assert platform_client.get(missing).status_code == 404
