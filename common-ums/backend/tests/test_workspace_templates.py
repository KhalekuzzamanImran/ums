import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from io import StringIO
from uuid import uuid4

import pytest
from apps.alerts.models import AlertInstance, AlertOccurrence, AlertRule
from apps.business.models import EmissionFactor
from apps.business.services.emissions import publish_emission_inventory
from apps.business.services.indicators import configure_indicator
from apps.business.services.utility_rollups import configure_utility_rollup
from apps.capabilities.services import configure_tenant, publish_catalog
from apps.catalog.models import Unit, Utility
from apps.configuration.models import (
    EquipmentAsset,
    EquipmentMeasurementBinding,
    EquipmentTemplate,
    UtilitySystem,
)
from apps.configuration.services.equipment_catalog import UTILITIES
from apps.devices.models import Device
from apps.licensing.entitlements import LicenseEvaluation
from apps.licensing.verification import VerifiedLicense
from apps.metrics.models import DeviceModelMetric, Metric
from apps.organizations.models import OrganizationMembership, Role
from apps.telemetry.models import NumericTelemetry, StateTelemetry
from apps.tenancy.models import MembershipStatus, TenantMembership
from apps.users.models import User
from apps.workspace.models import WorkspaceRevision
from apps.workspace.services import ROUTES, save_workspace, validate_definition
from apps.workspace.template_catalog import (
    GROUPS,
    NAVIGATION_PERMISSIONS,
    SCHEMA,
    TEMPLATES,
    apply_templates,
    catalog,
    preview_templates,
)
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from .test_worker_tenant_scope import resources as resources

EXPECTED_TEMPLATES = (
    "general",
    "executive",
    "utility_overview",
    "electricity",
    "water",
    "natural_gas",
    "diesel",
    "steam",
    "compressed_air",
    "thermal_energy",
    "utility_systems",
    "equipment_monitoring",
    "industrial_monitoring",
    "environmental_bms",
    "business_intelligence",
    "esg_sustainability",
    "alerts_events",
    "notifications",
    "maintenance_work_orders",
)
FEATURES = (
    "bms.telemetry",
    "utility.consumption",
    "utility.production",
    "utility.equipment",
    "business.derived_calculation",
    "business.emissions",
    "alerts.monitoring",
    "notifications.delivery",
    "maintenance.work_orders",
)
MODULES = sorted({feature.split(".")[0] for feature in FEATURES})
PERMISSIONS = (
    "view_numerictelemetry",
    "view_latestnumerictelemetry",
    "view_equipmentasset",
    "view_derivedmetric",
    "view_emissioninventoryresult",
    "view_alertinstance",
    "view_workorder",
    "view_statetelemetry",
)


def test_catalog_declares_19_consistent_versioned_templates():
    assert tuple(TEMPLATES) == EXPECTED_TEMPLATES
    utilities = set()
    for entry in catalog():
        template = TEMPLATES[entry["code"]]
        assert entry["version"] == template.version == 1
        assert entry["name"] and entry["description"]
        assert template.route in ROUTES
        assert set(entry["widgets"]) <= set(GROUPS)
        for requirement in entry["required"]:
            assert set(requirement["kinds"]) <= set(entry["widgets"][requirement["group"]])
        for recommendation in entry["recommended"]:
            assert recommendation["kind"] in entry["widgets"][recommendation["group"]]
        assert all(feature in NAVIGATION_PERMISSIONS for feature in template.features)
        if template.utility:
            utilities.add(template.utility)
    assert utilities == set(UTILITIES)


def test_navigation_groups_and_scopes_are_validated():
    group = {
        "code": "group",
        "label": "Group",
        "icon": "chart",
        "route": None,
        "feature": None,
        "permission": None,
        "children": [],
        "order": 1,
    }
    validate_definition({"navigation": [group], "dashboards": []})
    with pytest.raises(ValueError, match="Invalid navigation item"):
        validate_definition({"navigation": [{**group, "route": "dashboard"}], "dashboards": []})
    with pytest.raises(ValueError, match="scopes"):
        validate_definition({"navigation": [{**group, "scopes": ["floor"]}], "dashboards": []})
    with pytest.raises(ValueError, match="template records"):
        validate_definition({"navigation": [], "dashboards": [], "templates": [{"instance": 1}]})


def _customer(resources, settings, monkeypatch):
    for name in (
        "WORKSPACE_API_ENABLED",
        "UTILITY_ANALYTICS_API_ENABLED",
        "EQUIPMENT_API_ENABLED",
        "BMS_TELEMETRY_API_ENABLED",
        "ESG_API_ENABLED",
        "ALERT_API_ENABLED",
        "MAINTENANCE_API_ENABLED",
        "NOTIFICATION_API_ENABLED",
    ):
        setattr(settings, name, True)
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    (tenant, other), (endpoint, _) = resources
    primary = endpoint.device
    org, site = primary.organization, primary.site
    admin = User.objects.create_superuser(email="template-admin@example.test")
    reader = User.objects.create_user(email="template-reader@example.test")
    TenantMembership.objects.create(tenant=tenant, user=reader, status=MembershipStatus.ACTIVE)
    role = Role.objects.create(organization=org, code="TEMPLATES", name="Template reader")
    for codename in PERMISSIONS:
        role.permissions.add(Permission.objects.get(codename=codename))
    OrganizationMembership.objects.create(user=reader, organization=org, role=role)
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
    configure_tenant(tenant.public_id, actor=admin, modules=MODULES, features=list(FEATURES))
    license = VerifiedLicense(
        license_id=uuid4(),
        tenant_id=tenant.public_id,
        sequence=1,
        issued_at=0,
        not_before=0,
        expires_at=3600,
        modules=frozenset(MODULES),
        features=frozenset(FEATURES),
        device_capacity=20,
        collector_capacity=0,
    )
    monkeypatch.setattr(
        "apps.licensing.entitlements.evaluate_license",
        lambda _: LicenseEvaluation("VALID", license),
    )
    kwh = Unit.objects.create(code="kwh", name="kWh", symbol="kWh", dimension="energy")
    kg = Unit.objects.create(code="kg", name="kg", symbol="kg", dimension="mass")
    Unit.objects.create(code="kwh/kg", name="Energy intensity", symbol="kWh/kg")
    metrics = {}
    for name, unit, operation in (("energy", kwh, "consumption"), ("output", kg, "production")):
        metrics[name] = DeviceModelMetric.objects.create(
            device_model=primary.device_model,
            metric=Metric.objects.create(
                code=name,
                name=name,
                semantic="INCREMENTAL",
                value_type="NUMERIC",
                canonical_unit=unit,
            ),
            metadata={"utility_role": operation, "incremental": {"interval_seconds": 3600}},
        )
    template = EquipmentTemplate.objects.create(
        code="METERED",
        name="Metered equipment",
        kind="OTHER",
        device_model=primary.device_model,
        measurement_roles={
            "energy": {"required": True, "semantic": "INCREMENTAL", "unit": "kwh"},
            "output": {"required": True, "semantic": "INCREMENTAL", "unit": "kg"},
            "state": {"required": False, "semantic": "STATE", "unit": None},
        },
    )
    devices, assets = {}, {}
    for code in UTILITIES:
        device = (
            primary
            if code == "ELECTRICITY"
            else Device.objects.create(
                organization=org,
                site=site,
                device_model=primary.device_model,
                code=code,
                name=code,
            )
        )
        system = UtilitySystem.objects.create(
            site=site,
            utility=Utility.objects.create(code=code, name=UTILITIES[code]),
            code=code.lower(),
            name=UTILITIES[code],
        )
        asset = EquipmentAsset.objects.create(system=system, template=template, device=device)
        for role_code, metric in metrics.items():
            EquipmentMeasurementBinding.objects.create(
                asset=asset, device=device, measurement=metric, role=role_code
            )
        devices[code], assets[code] = device, asset
    start = datetime(2025, 1, 1, tzinfo=UTC)
    end = start + timedelta(hours=1)
    for row_id, (name, value) in enumerate((("energy", 96), ("output", 12)), 1):
        NumericTelemetry.objects.create(
            id=row_id,
            device=primary,
            device_model_metric=metrics[name],
            observed_at=end,
            value=value,
            quality="GOOD",
            source_protocol="SNMP",
            event_key=name,
            ingestion_batch_id=1,
            observed_tenant_id=tenant.public_id,
            observed_organization_id=org.public_id,
            observed_site_id=site.public_id,
        )
    state = DeviceModelMetric.objects.create(
        device_model=primary.device_model,
        metric=Metric.objects.create(
            code="run_state", name="Run state", semantic="STATE", value_type="STATE"
        ),
        metadata={
            "runtime": {
                "max_gap_seconds": 3600,
                "running": ["on"],
                "standby": ["idle"],
                "unavailable": ["fault"],
            }
        },
    )
    EquipmentMeasurementBinding.objects.create(
        asset=assets["ELECTRICITY"], device=primary, measurement=state, role="state"
    )
    for index, value in enumerate(("on", "fault", "fault")):
        StateTelemetry.objects.create(
            id=index + 1,
            device=primary,
            device_model_metric=state,
            observed_at=start + timedelta(hours=index),
            value=value,
            quality="GOOD",
            source_protocol="BACNET",
            event_key=f"state-{index}",
            ingestion_batch_id=1,
            observed_tenant_id=tenant.public_id,
            observed_organization_id=org.public_id,
            observed_site_id=site.public_id,
        )
    binding = {"device": str(primary.public_id)}
    indicator = configure_indicator(
        {
            "code": "intensity",
            "name": "Energy intensity",
            "unit": "kwh/kg",
            "expression": "energy / output",
            "valid_from": start.isoformat(),
            "inputs": {
                name: {**binding, "metric": str(metric.public_id)}
                for name, metric in metrics.items()
            },
        },
        actor=admin,
        organization_id=org.public_id,
        publish=True,
    )
    rollups = {}
    for operation, name in (("consumption", "energy"), ("production", "output")):
        rollups[operation] = configure_utility_rollup(
            {
                "code": operation,
                "utility": str(assets["ELECTRICITY"].system.utility.public_id),
                "operation": operation,
                "unit": metrics[name].metric.canonical_unit.code,
                "scope": {"kind": "organization", "id": str(org.public_id)},
                "meters": [
                    {
                        **binding,
                        "metric": str(metrics[name].public_id),
                        "boundary": [operation],
                    }
                ],
            },
            actor=admin,
            organization_id=org.public_id,
            publish=True,
        )["id"]
    factor = EmissionFactor.objects.create(
        organization=org,
        utility=assets["ELECTRICITY"].system.utility,
        name="Synthetic factor",
        factor=Decimal("0.5"),
        input_unit=kwh,
        output_unit=Unit.objects.create(
            code="kg_co2e", name="kg CO2e", symbol="kgCO2e", dimension="co2e"
        ),
        valid_from=date(2025, 1, 1),
        valid_to=date(2025, 2, 1),
        source="Synthetic test source",
    )
    inventory = publish_emission_inventory(
        {
            "code": "plant_emissions",
            "scope": "2",
            "method": "location_based",
            "category": "electricity",
            "activities": [{"rollup": rollups["consumption"], "factor": str(factor.public_id)}],
            "production": rollups["production"],
            "target": {"start": start.isoformat(), "end": end.isoformat(), "maximum": "50"},
        },
        actor=admin,
        organization_id=org.public_id,
        publish=True,
    )
    return {
        "tenant": tenant,
        "other": other,
        "org": org,
        "site": site,
        "admin": admin,
        "reader": reader,
        "role": role,
        "metrics": metrics,
        "devices": devices,
        "assets": assets,
        "formula": indicator["formula"],
        "rollups": rollups,
        "inventory": inventory["revision"],
        "period": {"start": start.isoformat(), "end": end.isoformat()},
    }


def _device(code, kind, customer, utility="ELECTRICITY", metric="energy"):
    return {
        "group": "device",
        "code": code,
        "label": code,
        "kind": kind,
        "device": str(customer["devices"][utility].public_id),
        "metric": str(customer["metrics"][metric].public_id),
    }


def _equipment(code, kind, customer, utility="ELECTRICITY", **bindings):
    return {
        "group": "equipment",
        "code": code,
        "label": code,
        "kind": kind,
        "asset": str(customer["assets"][utility].public_id),
        **bindings,
    }


def _operations(code, kind, **filters):
    return {
        "group": "operations",
        "code": code,
        "label": code,
        "kind": kind,
        "filters": {"lookback_hours": 24, **filters},
    }


def _instance(template, code, widgets, **extra):
    return {
        "template": template,
        "version": 1,
        "code": code,
        "label": code.replace("_", " ").title(),
        "widgets": widgets,
        **extra,
    }


def _minimal_instances(customer):
    ratio = {"consumption_role": "energy", "production_role": "output"}
    indicator = {
        "group": "indicator",
        "code": "intensity",
        "label": "Intensity",
        "kind": "indicator",
        "formula": customer["formula"],
    }
    rollup = {
        "group": "analytics",
        "code": "energy_total",
        "label": "Energy",
        "kind": "rollup_total",
        "revision": customer["rollups"]["consumption"],
    }
    emissions = {
        "group": "analytics",
        "code": "carbon",
        "label": "Emissions",
        "kind": "emissions",
        "revision": customer["inventory"],
    }
    instances = {
        "general": [
            _device("energy_kpi", "kpi", customer),
            _equipment("ready", "readiness", customer),
        ],
        "executive": [rollup, emissions, indicator, _operations("critical", "critical_alerts")],
        "utility_overview": [
            _device("energy", "consumption", customer),
            _equipment("intensity", "intensity", customer, **ratio),
        ],
        "utility_systems": [
            _equipment("ready", "readiness", customer),
            _operations("orders", "open_work_orders"),
        ],
        "equipment_monitoring": [
            _equipment("ready", "readiness", customer),
            _equipment("fresh", "freshness", customer, role="energy", max_age_seconds=900),
        ],
        "industrial_monitoring": [_device("energy_line", "line", customer)],
        "environmental_bms": [
            _device("energy_kpi", "kpi", customer),
            _operations("active", "active_alerts"),
        ],
        "business_intelligence": [
            indicator,
            _equipment("intensity", "intensity", customer, **ratio),
        ],
        "esg_sustainability": [emissions, indicator],
        "alerts_events": [
            _operations("active", "active_alerts"),
            _operations("severity", "alert_severity"),
        ],
        "notifications": [_operations("unread", "unread_notifications")],
        "maintenance_work_orders": [
            _operations("open", "open_work_orders"),
            _equipment("ready", "readiness", customer),
        ],
    }
    for code in UTILITIES:
        system = str(customer["assets"][code].system.public_id)
        instances[code.lower()] = [
            _device("consumption", "consumption", customer, utility=code),
            _equipment("intensity", "intensity", customer, utility=code, **ratio),
            _operations("alerts", "active_alerts", utility_system=system),
        ]
    return instances


@pytest.mark.postgres
@pytest.mark.django_db
def test_every_template_renders_validated_drafts_and_rejects_invalid_input(
    resources, settings, monkeypatch, tmp_path
):
    customer = _customer(resources, settings, monkeypatch)
    org = customer["org"]
    instances = _minimal_instances(customer)
    assert set(instances) == set(EXPECTED_TEMPLATES)
    for template, widgets in instances.items():
        manifest = {
            "schema": SCHEMA,
            "instances": [_instance(template, f"{template}_view", widgets)],
        }
        preview = preview_templates(org.public_id, manifest)
        definition = preview["definition"]
        assert definition["templates"] == [
            {"instance": f"{template}_view", "template": template, "version": 1}
        ]
        node = definition["navigation"][0]
        assert node["code"] == f"template.{template}_view"
        assert node["route"] == TEMPLATES[template].route
        assert node["scopes"] == list(TEMPLATES[template].scopes)
        groups = {widget["group"] for widget in widgets}
        for group in groups:
            (dashboard,) = definition[GROUPS[group]]
            assert dashboard["code"] == f"{template}_view"
        (readiness,) = preview["readiness"]
        assert readiness["template"] == template
        assert len(readiness["widgets"]) == len(widgets)
        assert all(entry["state"] for entry in readiness["widgets"])
    assert not WorkspaceRevision.objects.exists(), "Preview must not save revisions."

    # Unbound device measurements are reported honestly rather than as ready.
    preview = preview_templates(
        org.public_id,
        {
            "schema": SCHEMA,
            "instances": [
                _instance("industrial_monitoring", "plant", instances["industrial_monitoring"])
            ],
        },
    )
    assert preview["readiness"][0]["ready"] is False
    assert preview["readiness"][0]["widgets"][0]["state"] == "COLLECTION_UNCONFIGURED"
    assert preview["readiness"][0]["missing_recommended"] == [
        {"group": "equipment", "kind": "freshness"}
    ]

    def rejected(instances_value, message, **manifest):
        with pytest.raises(ValueError, match=message):
            preview_templates(
                org.public_id, {"schema": SCHEMA, "instances": instances_value, **manifest}
            )

    electricity = instances["electricity"]
    rejected([_instance("unknown", "bad", electricity)], "Unknown dashboard template")
    rejected([{**_instance("electricity", "bad", electricity), "version": 2}], "version 1")
    rejected([_instance("electricity", "bad-code", electricity)], "simple lowercase")
    rejected(
        [_instance("alerts_events", "bad", [_device("kpi", "kpi", customer)])],
        "does not offer device",
    )
    rejected(
        [_instance("esg_sustainability", "bad", [instances["esg_sustainability"][1]])],
        "requires at least one of",
    )
    rejected(
        [_instance("electricity", "bad", [_device("water", "consumption", customer, "WATER")])],
        "Electricity utility system sources only",
    )
    rejected(
        [
            _instance(
                "steam",
                "bad",
                [
                    _device("steam", "consumption", customer, "STEAM"),
                    _operations("alerts", "active_alerts"),
                ],
            )
        ],
        "Steam utility system sources only",
    )
    rejected(
        [_instance("executive", "bad", instances["executive"], scopes=["site"])],
        "applies to scopes",
    )
    rejected(
        [
            _instance("electricity", "dup", electricity),
            _instance("water", "dup", instances["water"]),
        ],
        "repeated",
    )
    rejected(
        [_instance("electricity", "bad", electricity, navigation={"group": "missing"})],
        "not declared",
    )
    rejected([_instance("electricity", "bad", electricity)], "manifest schema", schema="v0")
    rejected(
        [_instance("electricity", "bad", [{**electricity[0], "display": {"decimals": 9}}])],
        "decimals",
    )
    # A template whose navigation feature is not licensed is not applicable.
    configure_tenant(
        customer["tenant"].public_id,
        actor=customer["admin"],
        modules=MODULES,
        features=[feature for feature in FEATURES if feature != "business.emissions"],
    )
    rejected(
        [_instance("esg_sustainability", "esg", instances["esg_sustainability"])],
        "requires the business.emissions feature",
    )


@pytest.mark.postgres
@pytest.mark.django_db
def test_template_publication_navigation_and_independent_authorization(
    resources, settings, monkeypatch, tmp_path
):
    customer = _customer(resources, settings, monkeypatch)
    org, admin, reader = customer["org"], customer["admin"], customer["reader"]
    instances = _minimal_instances(customer)
    # A pre-existing hand-authored dashboard must survive template application.
    manual = _device("manual_kpi", "kpi", customer)
    save_workspace(
        org.public_id,
        {
            "navigation": [],
            "dashboards": [
                {
                    "code": "manual",
                    "label": "Manual",
                    "widgets": [
                        {
                            **{k: v for k, v in manual.items() if k != "group"},
                            "x": 0,
                            "y": 0,
                            "width": 4,
                            "height": 2,
                        }
                    ],
                }
            ],
        },
        actor=admin,
        publish=True,
    )
    electricity = instances["electricity"]
    electricity[0] = {
        **electricity[0],
        "display": {
            "refresh_seconds": 60,
            "decimals": 1,
            "thresholds": [{"value": 90, "level": "warning"}],
        },
    }
    manifest = {
        "schema": SCHEMA,
        "base": "published",
        "groups": [{"code": "utilities", "label": "Utilities", "icon": "utility", "order": 10}],
        "instances": [
            _instance("executive", "executive", instances["executive"]),
            _instance(
                "electricity",
                "electricity",
                electricity,
                navigation={"group": "utilities", "order": 1},
            ),
            _instance(
                "water", "water", instances["water"], navigation={"group": "utilities", "order": 2}
            ),
            _instance("equipment_monitoring", "equipment", instances["equipment_monitoring"]),
            _instance("business_intelligence", "insights", instances["business_intelligence"]),
            _instance("esg_sustainability", "esg", instances["esg_sustainability"]),
            _instance("alerts_events", "alerts", instances["alerts_events"]),
            _instance(
                "maintenance_work_orders", "maintenance", instances["maintenance_work_orders"]
            ),
        ],
    }
    with pytest.raises(PermissionDenied):
        apply_templates(org.public_id, manifest, actor=reader)
    draft = apply_templates(org.public_id, manifest, actor=admin)
    assert draft["created"] and draft["revision"].published_at is None
    assert apply_templates(org.public_id, manifest, actor=admin)["created"] is False
    published = apply_templates(org.public_id, manifest, actor=admin, publish=True)
    assert published["created"] and published["revision"].published_at is not None
    again = apply_templates(org.public_id, manifest, actor=admin, publish=True)
    assert again["created"] is False and again["revision"] == published["revision"]
    assert WorkspaceRevision.objects.filter(organization=org).count() == 3
    definition = published["revision"].definition
    assert [dashboard["code"] for dashboard in definition["dashboards"]][0] == "manual"
    # Reapplying with the published base replaces only template-owned items.
    reapplied = apply_templates(org.public_id, manifest, actor=admin, publish=True)
    assert reapplied["created"] is False
    conflict = {**manifest, "instances": [_instance("general", "manual", instances["general"])]}
    with pytest.raises(ValueError, match="conflicts"):
        apply_templates(org.public_id, conflict, actor=admin)

    client = APIClient()
    client.force_authenticate(reader)
    headers = {
        "HTTP_X_TENANT_ID": str(customer["tenant"].public_id),
        "HTTP_X_ORGANIZATION_ID": str(org.public_id),
    }

    def navigation(**extra):
        response = client.get("/api/v1/workspace/navigation/", **headers, **extra)
        assert response.status_code == 200
        return {
            item["code"]: [child["code"] for child in item["children"]]
            for item in response.json()["items"]
        }

    nav = navigation()
    assert nav["template_group.utilities"] == ["template.electricity", "template.water"]
    assert {
        "template.executive",
        "template.equipment",
        "template.insights",
        "template.esg",
        "template.alerts",
        "template.maintenance",
    } <= set(nav)
    # The executive template is organization-scoped and disappears in site context.
    site_nav = navigation(HTTP_X_SITE_ID=str(customer["site"].public_id))
    assert "template.executive" not in site_nav and "template.equipment" in site_nav

    def listed(route, params=None):
        response = client.get(route, params, **headers)
        assert response.status_code == 200
        return {
            dashboard["code"]: {widget["code"] for widget in dashboard["widgets"]}
            for dashboard in response.json()["dashboards"]
        }

    devices = listed("/api/v1/workspace/dashboards/")
    assert devices["electricity"] == {"consumption"} and devices["manual"] == {"manual_kpi"}
    device_widgets = client.get("/api/v1/workspace/dashboards/", **headers).json()["dashboards"]
    electricity_widget = next(
        widget
        for dashboard in device_widgets
        if dashboard["code"] == "electricity"
        for widget in dashboard["widgets"]
    )
    assert electricity_widget["display"]["refresh_seconds"] == 60
    data = client.get(
        "/api/v1/workspace/dashboards/electricity/widgets/consumption/",
        customer["period"],
        **headers,
    )
    assert data.status_code == 200 and Decimal(data.json()["quantity"]) == 96
    indicators = listed("/api/v1/workspace/indicator-dashboards/", customer["period"])
    assert indicators == {
        "executive": {"intensity"},
        "insights": {"intensity"},
        "esg": {"intensity"},
    }
    analytics = listed("/api/v1/workspace/analytics-dashboards/")
    assert analytics["executive"] == {"energy_total", "carbon"} and analytics["esg"] == {"carbon"}
    equipment = listed("/api/v1/workspace/equipment-analytics-dashboards/")
    assert equipment["equipment"] == {"ready", "fresh"}
    readiness = client.get(
        "/api/v1/workspace/equipment-analytics-dashboards/equipment/widgets/ready/", **headers
    )
    assert readiness.status_code == 200 and readiness.json()["completeness"] == "NOT_CONFIGURED"
    operations = listed("/api/v1/workspace/operations-dashboards/")
    assert operations["alerts"] == {"active", "severity"}
    active = client.get("/api/v1/workspace/operations-dashboards/alerts/widgets/active/", **headers)
    assert active.status_code == 200, active.json()

    # Revoking one feature permission hides only the dependent navigation and widgets.
    customer["role"].permissions.remove(Permission.objects.get(codename="view_derivedmetric"))
    nav = navigation()
    assert "template.insights" not in nav and "template.alerts" in nav
    assert listed("/api/v1/workspace/dashboards/")["electricity"] == {"consumption"}
    customer["role"].permissions.add(Permission.objects.get(codename="view_derivedmetric"))

    # Licensed feature removal hides ESG navigation and emissions widgets.
    configure_tenant(
        customer["tenant"].public_id,
        actor=admin,
        modules=MODULES,
        features=[feature for feature in FEATURES if feature != "business.emissions"],
    )
    assert "template.esg" not in navigation()
    assert "esg" not in listed("/api/v1/workspace/analytics-dashboards/")
    configure_tenant(
        customer["tenant"].public_id, actor=admin, modules=MODULES, features=list(FEATURES)
    )

    # Release switches remain authoritative for generated widgets.
    settings.ESG_API_ENABLED = False
    assert "esg" not in listed("/api/v1/workspace/analytics-dashboards/")
    settings.ESG_API_ENABLED = True

    # Another tenant's context is refused.
    wrong = {**headers, "HTTP_X_TENANT_ID": str(customer["other"].public_id)}
    assert client.get("/api/v1/workspace/navigation/", **wrong).status_code == 403
    assert client.get("/api/v1/workspace/dashboards/", **wrong).status_code == 403

    # The platform catalog, preview and application routes are superuser-only.
    assert client.get("/api/v1/workspace/templates/").status_code == 403
    admin_client = APIClient()
    admin_client.force_authenticate(admin)
    templates = admin_client.get("/api/v1/workspace/templates/").json()["templates"]
    assert [entry["code"] for entry in templates] == list(EXPECTED_TEMPLATES)
    body = {"organization": str(org.public_id), "manifest": manifest}
    preview = admin_client.post("/api/v1/workspace/templates/preview/", body, format="json")
    assert preview.status_code == 200 and len(preview.json()["readiness"]) == 8
    applied = admin_client.post(
        "/api/v1/workspace/templates/apply/", {**body, "publish": True}, format="json"
    )
    assert applied.status_code == 200 and applied.json()["created"] is False
    invalid = admin_client.post(
        "/api/v1/workspace/templates/preview/",
        {**body, "manifest": {"schema": SCHEMA, "instances": []}},
        format="json",
    )
    assert invalid.status_code == 400

    # The command offers discovery, preview, readiness and history.
    path = tmp_path / "templates.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    out = StringIO()
    call_command("configure_workspace_templates", "--catalog", stdout=out)
    assert len(json.loads(out.getvalue())) == 19
    common = ("--organization", str(org.public_id))
    out = StringIO()
    call_command("configure_workspace_templates", str(path), "--preview", *common, stdout=out)
    assert json.loads(out.getvalue())["definition"]["templates"][0]["instance"] == "executive"
    out = StringIO()
    call_command(
        "configure_workspace_templates",
        str(path),
        "--publish",
        "--actor",
        str(admin.public_id),
        *common,
        stdout=out,
    )
    assert json.loads(out.getvalue())["created"] is False
    out = StringIO()
    call_command("configure_workspace_templates", "--readiness", *common, stdout=out)
    assert {entry["instance"] for entry in json.loads(out.getvalue())} >= {"esg", "water"}
    out = StringIO()
    call_command("configure_workspace_templates", "--history", *common, stdout=out)
    assert [entry["version"] for entry in json.loads(out.getvalue())] == [3, 2, 1]


@pytest.mark.postgres
@pytest.mark.django_db
def test_equipment_and_operational_trend_handlers(resources, settings, monkeypatch, tmp_path):
    customer = _customer(resources, settings, monkeypatch)
    org, admin = customer["org"], customer["admin"]
    tenant, primary = customer["tenant"], customer["devices"]["ELECTRICITY"]
    ratio = {"consumption_role": "energy", "production_role": "output"}
    manifest = {
        "schema": SCHEMA,
        "instances": [
            _instance(
                "equipment_monitoring",
                "trends",
                [
                    _equipment("runtime", "runtime_trend", customer, role="state"),
                    _equipment("availability", "availability_trend", customer, role="state"),
                    _equipment("intensity", "intensity_trend", customer, **ratio),
                ],
            ),
            _instance(
                "alerts_events",
                "events",
                [
                    _operations("trend", "alert_trend", bucket_hours=6),
                    _operations("recent", "recent_alerts"),
                ],
            ),
        ],
    }
    for invalid, message in (
        (_equipment("bad", "efficiency_trend", customer, **ratio), "Wh, kWh, or MWh"),
        (_equipment("bad", "runtime_trend", customer, role="energy"), "state role"),
        (_operations("bad", "alert_trend", bucket_hours=7), "Trend buckets"),
        (_operations("bad", "active_alerts", bucket_hours=6), "Unsupported operational"),
    ):
        bad = {**manifest, "instances": [_instance("general", "bad", [invalid])]}
        with pytest.raises(ValueError, match=message):
            preview_templates(org.public_id, bad)
    sources = {
        "group": "operations",
        "code": "bad",
        "label": "bad",
        "kind": "recent_alerts",
        "sources": [str(uuid4())],
    }
    with pytest.raises(ValueError, match="require filters"):
        preview_templates(
            org.public_id, {**manifest, "instances": [_instance("general", "bad", [sources])]}
        )
    apply_templates(org.public_id, manifest, actor=admin, publish=True)

    now = timezone.now()
    rule = AlertRule.objects.create(organization=org, code="HIGH", name="High")
    context = {
        "evaluator": "numeric-threshold.v1",
        "ownership": {
            "observed_tenant_id": str(tenant.public_id),
            "observed_organization_id": str(org.public_id),
            "observed_site_id": str(primary.site.public_id),
            "observed_location_id": None,
        },
    }
    alerts = AlertInstance.objects.bulk_create(
        [
            AlertInstance(
                organization=org,
                rule=rule,
                site=primary.site,
                device=primary,
                dedup_key=f"alert-{index}",
                title="High",
                severity="CRITICAL" if index % 2 else "WARNING",
                first_triggered_at=now - timedelta(hours=30),
                last_triggered_at=now - timedelta(minutes=10 + index),
                context=context,
            )
            for index in range(12)
        ]
    )
    AlertOccurrence.objects.bulk_create(
        [
            AlertOccurrence(alert=alert, occurrence_type="TRIGGERED", occurred_at=occurred_at)
            for alert in alerts
            for occurred_at in (now - timedelta(minutes=10), now - timedelta(hours=30))
        ]
        + [
            AlertOccurrence(
                alert=alerts[0], occurrence_type="TRIGGERED", occurred_at=now - timedelta(hours=8)
            ),
            AlertOccurrence(alert=alerts[0], occurrence_type="ACKNOWLEDGED", occurred_at=now),
        ]
    )

    client = APIClient()
    client.force_authenticate(customer["reader"])
    headers = {
        "HTTP_X_TENANT_ID": str(tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(org.public_id),
    }
    base = "/api/v1/workspace/equipment-analytics-dashboards/trends/widgets/"
    start = datetime(2025, 1, 1, tzinfo=UTC)
    window = {
        "start": start.isoformat(),
        "end": (start + timedelta(hours=2)).isoformat(),
        "bucket_hours": 1,
    }
    runtime = client.get(base + "runtime/", window, **headers)
    assert runtime.status_code == 200, runtime.json()
    body = runtime.json()
    assert body["completeness"] == "COMPLETE" and body["value"] is None
    assert [Decimal(bucket["value"]) for bucket in body["buckets"]] == [3600, 0]
    availability = client.get(base + "availability/", window, **headers).json()
    assert [Decimal(bucket["value"]) for bucket in availability["buckets"]] == [100, 0]
    intensity = client.get(base + "intensity/", window, **headers).json()
    assert intensity["unit"] == "kWh/kg" and intensity["completeness"] == "PARTIAL"
    first, second = intensity["buckets"]
    assert Decimal(first["value"]) == 8 and first["completeness"] == "COMPLETE"
    # The hour without readings stays unavailable instead of becoming zero.
    assert second["value"] is None and second["completeness"] == "INCOMPLETE_INPUT"
    assert (
        client.get(base + "runtime/", {**window, "bucket_hours": 5}, **headers).status_code == 400
    )
    no_bucket = {key: value for key, value in window.items() if key != "bucket_hours"}
    assert client.get(base + "runtime/", no_bucket, **headers).status_code == 400

    events = "/api/v1/workspace/operations-dashboards/events/widgets/"
    trend = client.get(events + "trend/", **headers)
    assert trend.status_code == 200, trend.json()
    trend = trend.json()
    assert trend["counts"] == {"triggered": 13}
    assert [bucket["count"] for bucket in trend["buckets"]] == [0, 0, 1, 12]
    recent = client.get(events + "recent/", **headers).json()
    assert recent["counts"] == {"total": 12} and recent["truncated"] is True
    assert len(recent["items"]) == 10
    assert recent["items"][0]["id"] == str(alerts[0].public_id)

    # Revoking state telemetry hides runtime trends only; alert permission gates events.
    customer["role"].permissions.remove(Permission.objects.get(codename="view_statetelemetry"))
    assert client.get(base + "runtime/", window, **headers).status_code == 404
    assert client.get(base + "intensity/", window, **headers).status_code == 200
    customer["role"].permissions.remove(Permission.objects.get(codename="view_alertinstance"))
    assert client.get(events + "recent/", **headers).status_code == 404
    wrong = {**headers, "HTTP_X_TENANT_ID": str(customer["other"].public_id)}
    assert client.get(events + "trend/", **wrong).status_code == 403


@pytest.mark.postgres
@pytest.mark.django_db
def test_equipment_comparisons_site_comparison_and_distribution(
    resources, settings, monkeypatch, tmp_path
):
    customer = _customer(resources, settings, monkeypatch)
    org, admin = customer["org"], customer["admin"]
    ratio = {"consumption_role": "energy", "production_role": "output"}
    assets = [str(customer["assets"][code].public_id) for code in ("ELECTRICITY", "WATER")]

    def comparison(code, kind, **bindings):
        return {
            "group": "equipment",
            "code": code,
            "label": code,
            "kind": kind,
            "assets": assets,
            **bindings,
        }

    def rollup(code, kind):
        return {
            "group": "analytics",
            "code": code,
            "label": code,
            "kind": kind,
            "revision": customer["rollups"]["consumption"],
        }

    manifest = {
        "schema": SCHEMA,
        "instances": [
            _instance(
                "utility_overview",
                "overview",
                [
                    comparison("intensity", "intensity_comparison", **ratio),
                    _equipment("single", "intensity", customer, **ratio),
                    rollup("sites", "site_comparison"),
                    rollup("distribution", "utility_distribution"),
                ],
            )
        ],
    }
    for invalid, message in (
        (comparison("bad", "runtime_comparison", role="state"), "unavailable"),
        ({**comparison("bad", "intensity_comparison", **ratio), "assets": assets[:1]}, "2 to 10"),
        ({**comparison("bad", "intensity_comparison", **ratio), "assets": assets * 2}, "distinct"),
    ):
        bad = {**manifest, "instances": [_instance("equipment_monitoring", "bad", [invalid])]}
        with pytest.raises(ValueError, match=message):
            preview_templates(org.public_id, bad)
    # Widget shapes are discriminated by kind: one asset or a list of assets, never both.
    for invalid in (
        {**comparison("bad", "intensity_comparison", **ratio), "asset": assets[0]},
        {**_equipment("bad", "intensity", customer, **ratio), "assets": assets},
        {
            k: v
            for k, v in comparison("bad", "intensity_comparison", **ratio).items()
            if k != "assets"
        },
    ):
        bad = {**manifest, "instances": [_instance("equipment_monitoring", "bad", [invalid])]}
        with pytest.raises(ValueError, match="do not match|2 to 10|Invalid"):
            preview_templates(org.public_id, bad)
    apply_templates(org.public_id, manifest, actor=admin, publish=True)

    client = APIClient()
    client.force_authenticate(customer["reader"])
    headers = {
        "HTTP_X_TENANT_ID": str(customer["tenant"].public_id),
        "HTTP_X_ORGANIZATION_ID": str(org.public_id),
    }
    period = customer["period"]
    listing = client.get("/api/v1/workspace/equipment-analytics-dashboards/", **headers).json()
    shapes = {w["code"]: w for w in listing["dashboards"][0]["widgets"]}
    # Existing single-asset clients keep receiving `asset`; comparisons use `assets` only.
    assert shapes["single"]["asset"] == assets[0] and "assets" not in shapes["single"]
    assert shapes["intensity"]["assets"] == assets and "asset" not in shapes["intensity"]
    single = client.get(
        "/api/v1/workspace/equipment-analytics-dashboards/overview/widgets/single/",
        period,
        **headers,
    ).json()
    assert single["comparison"] is None and Decimal(single["value"]) == 8
    url = "/api/v1/workspace/equipment-analytics-dashboards/overview/widgets/intensity/"
    body = client.get(url, period, **headers).json()
    assert body["kind"] == "intensity_comparison" and body["unit"] == "kWh/kg"
    assert body["completeness"] == "PARTIAL" and body["value"] is None
    by_asset = {entry["asset"]: entry for entry in body["comparison"]}
    assert Decimal(by_asset[assets[0]]["value"]) == 8
    # The asset without readings stays unavailable rather than being reported as zero.
    assert by_asset[assets[1]]["value"] is None
    assert by_asset[assets[1]]["completeness"] == "INCOMPLETE_INPUT"
    assert client.get(url, **headers).status_code == 400

    analytics = "/api/v1/workspace/analytics-dashboards/overview/widgets/"
    sites = client.get(analytics + "sites/", period, **headers)
    assert sites.status_code == 200 and sites.json()["sites"][0]["site"]
    distribution = client.get(analytics + "distribution/", period, **headers).json()
    assert Decimal(distribution["sources"][0]["share_percent"]) == 100

    # A comparison is shown only while every compared asset remains readable.
    water = customer["devices"]["WATER"]
    water.is_active = False
    water.save(update_fields=["is_active"])
    listing = client.get("/api/v1/workspace/equipment-analytics-dashboards/", **headers).json()
    # The comparison disappears while the unrelated single-asset widget stays visible.
    assert [w["code"] for w in listing["dashboards"][0]["widgets"]] == ["single"]
    assert client.get(url, period, **headers).status_code == 404
