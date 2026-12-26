import json
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from uuid import uuid4

import pytest
from apps.business.services.equipment_analytics import (
    consumption_intensity,
    equipment_energy_efficiency,
    runtime_period,
)
from apps.capabilities.services import configure_tenant, publish_catalog
from apps.catalog.models import Unit, Utility
from apps.configuration.models import (
    EquipmentAsset,
    EquipmentMeasurementBinding,
    EquipmentTemplate,
    UtilitySystem,
)
from apps.devices.models import Device
from apps.licensing.entitlements import LicenseEvaluation
from apps.licensing.verification import VerifiedLicense
from apps.metrics.models import DeviceModelMetric, Metric
from apps.organizations.models import Location, OrganizationMembership, Role
from apps.telemetry.models import LatestNumericTelemetry, NumericTelemetry, StateTelemetry
from apps.tenancy.models import MembershipStatus, TenantMembership
from apps.users.models import User
from apps.workspace.models import WorkspaceRevision
from apps.workspace.services import save_workspace
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from .test_worker_tenant_scope import resources as resources


def test_intensity_preserves_missing_input_and_zero_denominator():
    fuel = {"quantity": "2.5", "unit": "m³"}
    production = {"quantity": "0.5", "unit": "t"}
    assert consumption_intensity(fuel, production) == {
        "quantity": "5",
        "unit": "m³/t",
        "completeness": "COMPLETE",
    }
    assert (
        consumption_intensity(fuel, {**production, "quantity": "0"})["completeness"]
        == "ZERO_PRODUCTION"
    )
    assert consumption_intensity({**fuel, "quantity": None}, production)["quantity"] is None


@pytest.mark.postgres
@pytest.mark.django_db
def test_equipment_intensity_and_published_widgets_enforce_secondary_scope(
    resources, settings, monkeypatch, tmp_path
):
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    settings.EQUIPMENT_API_ENABLED = True
    settings.UTILITY_ANALYTICS_API_ENABLED = True
    settings.WORKSPACE_API_ENABLED = True
    (tenant, other), (endpoint, _) = resources
    primary = endpoint.device
    org = primary.organization
    admin = User.objects.create_superuser(email="role-analytics-admin@example.test")
    reader = User.objects.create_user(email="role-analytics-reader@example.test")
    TenantMembership.objects.create(tenant=tenant, user=reader, status=MembershipStatus.ACTIVE)
    role = Role.objects.create(organization=org, code="METER", name="Meter reader")
    role.permissions.add(
        Permission.objects.get(
            content_type__app_label="configuration", codename="view_equipmentasset"
        ),
        Permission.objects.get(
            content_type__app_label="telemetry", codename="view_numerictelemetry"
        ),
        Permission.objects.get(codename="view_statetelemetry"),
    )
    meter_location = Location.objects.create(site=primary.site, code="MTR", name="Meter room")
    primary.location = Location.objects.create(site=primary.site, code="GEN", name="Equipment room")
    primary.save()
    OrganizationMembership.objects.create(
        user=reader, organization=org, role=role, location=primary.location
    )
    secondary = Device.objects.create(
        organization=org,
        site=primary.site,
        location=meter_location,
        device_model=primary.device_model,
        code="OUTPUT",
        name="Output meter",
    )
    features = ["utility.equipment", "utility.consumption", "utility.production", "bms.telemetry"]
    publish_catalog(
        {
            "modules": [{"code": "utility", "label": "Utility"}, {"code": "bms", "label": "BMS"}],
            "features": [
                {"code": feature, "label": feature, "module": feature.split(".")[0]}
                for feature in features
            ],
        },
        actor=admin,
    )
    configure_tenant(tenant.public_id, actor=admin, modules=["utility", "bms"], features=features)
    license = VerifiedLicense(
        license_id=uuid4(),
        tenant_id=tenant.public_id,
        sequence=1,
        issued_at=0,
        not_before=0,
        expires_at=3600,
        modules=frozenset({"utility", "bms"}),
        features=frozenset(features),
        device_capacity=2,
        collector_capacity=0,
    )
    monkeypatch.setattr(
        "apps.licensing.entitlements.evaluate_license",
        lambda _: LicenseEvaluation("VALID", license),
    )
    template = EquipmentTemplate.objects.create(
        code="BOILER",
        name="Boiler",
        kind="STEAM_BOILER",
        device_model=primary.device_model,
        measurement_roles={
            "fuel": {"required": True, "semantic": "INCREMENTAL", "unit": "m3"},
            "output": {"required": True, "semantic": "INCREMENTAL", "unit": "kg"},
            "energy_in": {"required": False, "semantic": "INCREMENTAL", "unit": "wh"},
            "energy_out": {"required": False, "semantic": "INCREMENTAL", "unit": "kwh"},
            "state": {"required": True, "semantic": "STATE", "unit": None},
        },
    )
    system = UtilitySystem.objects.create(
        site=primary.site,
        utility=Utility.objects.create(code="steam", name="Steam"),
        code="boiler",
        name="Boiler",
    )
    asset = EquipmentAsset.objects.create(system=system, device=primary, template=template)
    end = timezone.now().replace(second=0, microsecond=0)
    start = end - timedelta(minutes=1)
    for row_id, device, role_code, unit, value, utility_role in (
        (1, primary, "fuel", "m3", 12, "consumption"),
        (2, secondary, "output", "kg", 60, "production"),
        (3, primary, "energy_in", "wh", 2000, "consumption"),
        (4, secondary, "energy_out", "kwh", 1.5, "production"),
    ):
        metric = DeviceModelMetric.objects.create(
            device_model=primary.device_model,
            metric=Metric.objects.create(
                code=role_code,
                name=role_code,
                semantic="INCREMENTAL",
                value_type="NUMERIC",
                canonical_unit=Unit.objects.create(
                    code=unit,
                    name=unit,
                    symbol=unit,
                    dimension="energy" if unit in {"wh", "kwh"} else "other",
                ),
            ),
            metadata={"utility_role": utility_role, "incremental": {"interval_seconds": 60}},
        )
        EquipmentMeasurementBinding.objects.create(
            asset=asset, device=device, measurement=metric, role=role_code
        )
        NumericTelemetry.objects.create(
            id=row_id,
            device=device,
            device_model_metric=metric,
            observed_at=end,
            value=value,
            quality="GOOD",
            source_protocol="SNMP",
            event_key=role_code,
            ingestion_batch_id=1,
            observed_tenant_id=tenant.public_id,
            observed_organization_id=org.public_id,
            observed_site_id=device.site.public_id,
            observed_location_id=device.location.public_id,
        )
    state_metric = DeviceModelMetric.objects.create(
        device_model=secondary.device_model,
        metric=Metric.objects.create(
            code="operation-state", name="State", semantic="STATE", value_type="STATE"
        ),
        metadata={
            "runtime": {
                "max_gap_seconds": 30,
                "running": ["on"],
                "standby": ["idle"],
                "unavailable": ["fault"],
            }
        },
    )
    EquipmentMeasurementBinding.objects.create(
        asset=asset, device=secondary, measurement=state_metric, role="state"
    )
    for index, value in enumerate(("on", "fault", "fault")):
        StateTelemetry.objects.create(
            id=index + 1,
            observed_at=start + timedelta(seconds=30 * index),
            device=secondary,
            device_model_metric=state_metric,
            value=value,
            quality="GOOD",
            source_protocol="SNMP",
            event_key=f"state-{index}",
            ingestion_batch_id=1,
            observed_tenant_id=tenant.public_id,
            observed_organization_id=org.public_id,
            observed_site_id=secondary.site.public_id,
            observed_location_id=meter_location.public_id,
        )
    dashboard = {
        "code": "boiler",
        "label": "Boiler system",
        "view": "utility_system",
        "widgets": [
            {
                "code": "fuel",
                "label": "Fuel",
                "kind": "consumption",
                "asset": str(asset.public_id),
                "role": "fuel",
            },
            {
                "code": "output",
                "label": "Steam",
                "kind": "production",
                "asset": str(asset.public_id),
                "role": "output",
            },
        ],
    }
    manifest = tmp_path / "dashboard.json"
    manifest.write_text(json.dumps(dashboard), encoding="utf-8")
    args = (
        str(manifest),
        "--equipment-template",
        "--actor",
        str(admin.public_id),
        "--organization",
        str(org.public_id),
    )
    call_command("configure_workspace", *args, stdout=StringIO())
    assert WorkspaceRevision.objects.get().published_at is None
    call_command("configure_workspace", *args, "--publish", stdout=StringIO())
    assert WorkspaceRevision.objects.get(version=2).published_at is not None
    route = reverse("equipment-intensity", args=[asset.public_id])
    period_route = reverse("equipment-period", args=[asset.public_id])
    runtime_route = reverse("equipment-runtime", args=[asset.public_id])
    widget_route = "/api/v1/workspace/dashboards/boiler/widgets/output/"
    headers = {
        "HTTP_X_TENANT_ID": str(tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(org.public_id),
    }
    query = {"start": start.isoformat(), "end": end.isoformat()}
    inputs = {**query, "consumption_role": "fuel", "production_role": "output"}
    client = APIClient()
    client.force_authenticate(reader)
    assert client.get(route, inputs, **headers).status_code == 404
    assert client.get(widget_route, query, **headers).status_code == 404
    assert client.get(runtime_route, {**query, "role": "state"}, **headers).status_code == 404
    assert (
        client.get(
            period_route, {**query, "operation": "consumption", "role": "fuel"}, **headers
        ).status_code
        == 200
    )
    grant = OrganizationMembership.objects.create(
        user=reader, organization=org, role=role, location=meter_location
    )
    response = client.get(route, inputs, **headers)
    assert response.status_code == 200
    assert Decimal(response.json()["quantity"]) == Decimal("0.2")
    assert response.json()["unit"] == "m3/kg"
    assert response.json()["production"]["device"] == str(secondary.public_id)
    efficiency_route = reverse("equipment-energy-efficiency", args=[asset.public_id])
    assert client.get(efficiency_route, inputs, **headers).status_code == 400
    energy_inputs = {**query, "consumption_role": "energy_in", "production_role": "energy_out"}
    efficiency = client.get(efficiency_route, energy_inputs, **headers)
    assert efficiency.status_code == 200
    assert Decimal(efficiency.json()["quantity"]) == 75
    assert efficiency.json()["unit"] == "%"
    settings.UTILITY_ANALYTICS_API_ENABLED = False
    assert client.get(efficiency_route, energy_inputs, **headers).status_code == 404
    settings.UTILITY_ANALYTICS_API_ENABLED = True
    runtime = client.get(runtime_route, {**query, "role": "state"}, **headers)
    assert runtime.status_code == 200
    assert Decimal(runtime.json()["runtime_seconds"]) == 30
    assert Decimal(runtime.json()["availability_percent"]) == 50
    widget = client.get(widget_route, query, **headers)
    assert widget.status_code == 200
    assert Decimal(widget.json()["quantity"]) == 60

    grant = _assert_equipment_analytics_widgets(
        client,
        headers,
        query,
        settings=settings,
        tenant=tenant,
        other=other,
        admin=admin,
        asset=asset,
        role=role,
        reader=reader,
        grant=grant,
        meter_location=meter_location,
        features=features,
    )
    wrong_tenant = {**headers, "HTTP_X_TENANT_ID": str(other.public_id)}
    assert client.get(route, inputs, **wrong_tenant).status_code == 403
    NumericTelemetry.objects.filter(device=secondary).update(observed_tenant_id=other.public_id)
    missing = client.get(route, inputs, **headers).json()
    assert missing["quantity"] is None and missing["production"]["completeness"] == "NO_DATA"
    grant.delete()
    assert client.get(route, inputs, **headers).status_code == 404


def _analytics_widget(code, kind, asset, x, y, **bindings):
    return {
        "code": code,
        "label": code,
        "kind": kind,
        "asset": str(asset.public_id),
        **bindings,
        "x": x,
        "y": y,
        "width": 4,
        "height": 2,
    }


def _assert_equipment_analytics_widgets(
    client,
    headers,
    query,
    *,
    settings,
    tenant,
    other,
    admin,
    asset,
    role,
    reader,
    grant,
    meter_location,
    features,
):
    """Published equipment analytics widgets reuse services and authorize every source."""
    settings.BMS_TELEMETRY_API_ENABLED = True
    org = asset.device.organization
    ratio = {"consumption_role": "energy_in", "production_role": "energy_out"}
    widgets = [
        _analytics_widget("runtime", "runtime", asset, 0, 0, role="state"),
        _analytics_widget("availability", "availability", asset, 4, 0, role="state"),
        _analytics_widget("efficiency", "energy_efficiency", asset, 8, 0, **ratio),
        _analytics_widget(
            "intensity",
            "intensity",
            asset,
            0,
            2,
            consumption_role="fuel",
            production_role="output",
        ),
        _analytics_widget(
            "energy_intensity",
            "energy_intensity",
            asset,
            4,
            2,
            consumption_role="energy_in",
            production_role="output",
        ),
        _analytics_widget("readiness", "readiness", asset, 8, 2),
        _analytics_widget("freshness", "freshness", asset, 0, 4, role="fuel", max_age_seconds=300),
    ]

    def publish(entries):
        definition = {
            "navigation": [],
            "dashboards": [],
            "equipment_analytics_dashboards": [
                {"code": "boiler_analytics", "label": "Boiler analytics", "widgets": entries}
            ],
        }
        return save_workspace(org.public_id, definition, actor=admin, publish=True)

    # Publication rejects bindings that the reused calculations cannot serve.
    for invalid, message in (
        (
            _analytics_widget(
                "bad",
                "energy_efficiency",
                asset,
                0,
                0,
                **{
                    "consumption_role": "fuel",
                    "production_role": "output",
                },
            ),
            "Wh, kWh, or MWh",
        ),
        (
            _analytics_widget(
                "bad",
                "specific_fuel_consumption",
                asset,
                0,
                0,
                **{
                    "consumption_role": "fuel",
                    "production_role": "energy_out",
                },
            ),
            "mass or volume",
        ),
        (
            _analytics_widget(
                "bad",
                "energy_intensity",
                asset,
                0,
                0,
                **{
                    "consumption_role": "fuel",
                    "production_role": "output",
                },
            ),
            "energy consumption",
        ),
        (_analytics_widget("bad", "runtime", asset, 0, 0, role="fuel"), "state role"),
        (_analytics_widget("bad", "runtime", asset, 0, 0, **ratio), "do not match"),
        (_analytics_widget("bad", "readiness", asset, 0, 0, role="state"), "do not match"),
        (
            _analytics_widget("bad", "freshness", asset, 0, 0, role="fuel", max_age_seconds=0),
            "Maximum age",
        ),
        (_analytics_widget("bad", "runtime", asset, 0, 0, role="missing"), "unavailable"),
        ({**widgets[0], "asset": str(uuid4())}, "unavailable"),
        (
            _analytics_widget(
                "bad", "intensity", asset, 0, 0, consumption_role="fuel", production_role="fuel"
            ),
            "distinct",
        ),
    ):
        with pytest.raises(ValueError, match=message):
            publish([invalid])
    publish(widgets)

    list_url = "/api/v1/workspace/equipment-analytics-dashboards/"
    base = list_url + "boiler_analytics/widgets/"

    def listed():
        response = client.get(list_url, **headers)
        assert response.status_code == 200
        dashboards = response.json()["dashboards"]
        return {entry["code"]: entry for entry in (dashboards[0]["widgets"] if dashboards else [])}

    # Freshness needs the latest-value grant, which the reader does not hold yet.
    visible = listed()
    assert set(visible) == {
        "runtime",
        "availability",
        "efficiency",
        "intensity",
        "energy_intensity",
        "readiness",
    }
    assert visible["intensity"]["unit"] == "m3/kg"
    assert visible["efficiency"]["unit"] == "%"
    assert client.get(base + "freshness/", **headers).status_code == 404

    runtime = client.get(base + "runtime/", query, **headers).json()
    assert Decimal(runtime["value"]) == 30 and runtime["unit"] == "s"
    assert runtime["completeness"] == "COMPLETE"
    assert runtime["sources"][0]["role"] == "state"
    availability = client.get(base + "availability/", query, **headers).json()
    assert Decimal(availability["value"]) == 50 and availability["unit"] == "%"
    efficiency = client.get(base + "efficiency/", query, **headers).json()
    assert Decimal(efficiency["value"]) == 75 and efficiency["completeness"] == "COMPLETE"
    assert [source["role"] for source in efficiency["sources"]] == ["energy_in", "energy_out"]
    intensity = client.get(base + "intensity/", query, **headers).json()
    assert Decimal(intensity["value"]) == Decimal("0.2") and intensity["unit"] == "m3/kg"
    energy_intensity = client.get(base + "energy_intensity/", query, **headers).json()
    assert Decimal(energy_intensity["value"]) == Decimal(2000) / 60
    readiness = client.get(base + "readiness/", **headers)
    assert readiness.status_code == 200
    assert readiness.json()["value"] is None
    assert readiness.json()["completeness"] == "NOT_CONFIGURED"
    assert {entry["role"] for entry in readiness.json()["roles"]} == {
        "fuel",
        "output",
        "energy_in",
        "energy_out",
        "state",
    }
    # Period kinds refuse to compute without an explicit period.
    assert client.get(base + "runtime/", **headers).status_code == 400
    assert client.get(base + "unknown/", query, **headers).status_code == 404

    # Freshness: missing latest data is reported as MISSING, never as a fabricated age.
    role.permissions.add(Permission.objects.get(codename="view_latestnumerictelemetry"))
    freshness = client.get(base + "freshness/", **headers).json()
    assert freshness["completeness"] == "MISSING" and freshness["value"] is None
    fuel = asset.role_bindings.get(role="fuel")
    latest = LatestNumericTelemetry.objects.create(
        device=fuel.device,
        device_model_metric=fuel.measurement,
        observed_at=timezone.now() - timedelta(seconds=30),
        value=12,
        quality="GOOD",
        source_protocol="SNMP",
        observed_tenant_id=tenant.public_id,
        observed_organization_id=org.public_id,
        observed_site_id=fuel.device.site.public_id,
        observed_location_id=fuel.device.location.public_id,
    )
    freshness = client.get(base + "freshness/", **headers).json()
    assert freshness["completeness"] == "FRESH" and int(freshness["value"]) >= 30
    latest.observed_at = timezone.now() - timedelta(hours=1)
    latest.save()
    assert client.get(base + "freshness/", **headers).json()["completeness"] == "STALE"

    # Revoking the grant for one underlying source hides every widget that depends on it.
    OrganizationMembership.objects.filter(pk=grant.pk).delete()
    assert set(listed()) == {"freshness"}
    for code in ("runtime", "availability", "efficiency", "intensity", "energy_intensity"):
        assert client.get(base + code + "/", query, **headers).status_code == 404
    assert client.get(base + "readiness/", **headers).status_code == 404
    assert client.get(base + "freshness/", **headers).status_code == 200
    grant = OrganizationMembership.objects.create(
        user=reader, organization=org, role=role, location=meter_location
    )
    assert len(listed()) == 7

    # Removing a licensed feature hides the ratio widgets without affecting runtime.
    reduced = [feature for feature in features if feature != "utility.production"]
    configure_tenant(tenant.public_id, actor=admin, modules=["utility", "bms"], features=reduced)
    assert set(listed()) == {"runtime", "availability", "readiness", "freshness"}
    assert client.get(base + "efficiency/", query, **headers).status_code == 404
    configure_tenant(tenant.public_id, actor=admin, modules=["utility", "bms"], features=features)

    # Release switches remain authoritative.
    settings.UTILITY_ANALYTICS_API_ENABLED = False
    assert set(listed()) == {"readiness", "freshness"}
    assert client.get(base + "runtime/", query, **headers).status_code == 404
    settings.UTILITY_ANALYTICS_API_ENABLED = True

    # Another tenant's context cannot read this organization's widgets.
    wrong_tenant = {**headers, "HTTP_X_TENANT_ID": str(other.public_id)}
    assert client.get(list_url, **wrong_tenant).status_code == 403
    assert client.get(base + "runtime/", query, **wrong_tenant).status_code == 403
    role.permissions.remove(Permission.objects.get(codename="view_latestnumerictelemetry"))
    return grant


def test_runtime_requires_ordered_fresh_classified_samples():
    end = timezone.now()
    start = end - timedelta(seconds=60)
    options = {
        "start": start,
        "end": end,
        "states": {"ON": "running", "OFF": "unavailable"},
        "max_gap": timedelta(seconds=60),
    }
    rows = [(start, "ON", "GOOD"), (end, "OFF", "GOOD")]
    assert runtime_period(rows, **options)["runtime_seconds"] == "60"
    assert runtime_period(rows, **options)["availability_percent"] == "100"
    for corrupt, reason in (
        ([rows[1]], "MISSING_BOUNDARY"),
        ([rows[0], *rows], "GAP_OR_ORDER"),
        ([(start, "OTHER", "GOOD"), rows[1]], "UNKNOWN_STATE"),
        ([(start, "ON", "BAD"), rows[1]], "QUALITY"),
    ):
        result = runtime_period(corrupt, **options)
        assert result["completeness"] == reason
        assert result["runtime_seconds"] is None and result["availability_percent"] is None


def test_energy_efficiency_converts_compatible_inputs_and_refuses_invalid_units():
    fuel = {"quantity": "2000", "unit_code": "wh", "unit_dimension": "energy"}
    output = {"quantity": "1.5", "unit_code": "kwh", "unit_dimension": "energy"}
    assert equipment_energy_efficiency(fuel, output) == {
        "quantity": "75.00",
        "unit": "%",
        "completeness": "COMPLETE",
    }
    assert (
        equipment_energy_efficiency({**fuel, "quantity": "0"}, output)["completeness"]
        == "ZERO_CONSUMPTION"
    )
    assert equipment_energy_efficiency(fuel, {**output, "quantity": None})["quantity"] is None
    with pytest.raises(ValueError, match="requires Wh"):
        equipment_energy_efficiency(fuel, {**output, "unit_code": "kw", "unit_dimension": "power"})
