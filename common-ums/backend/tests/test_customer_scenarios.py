"""Synthetic customer acceptance scenarios A (BMS) and B (utility).

Both customers are declared only through onboarding and activation manifests and
exercised through backend services and the primary API router. No application
code is specific to either customer. Licenses are synthetic Ed25519-signed
payloads; telemetry, protocol endpoints and notification providers are fakes.
"""

import base64
import hashlib
import json
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from apps.alerts.models import AlertInstance, AlertRule
from apps.alerts.services.numeric_evaluation import evaluate_numeric_alert
from apps.capabilities.services import publish_catalog
from apps.configuration.models import OnboardingRevision
from apps.configuration.services.onboarding import apply_onboarding, preview_onboarding
from apps.configuration.services.onboarding_activation import (
    activate_onboarding,
    preview_activation,
)
from apps.devices.models import BacnetPoint, Device
from apps.edge.models import EdgeCollector
from apps.licensing.models import Installation
from apps.maintenance.models import MaintenancePlan, WorkOrder
from apps.maintenance.services.orders import schedule_due_plan
from apps.notifications.models import NotificationDelivery
from apps.notifications.tasks import dispatch_pending, route_recent_occurrences
from apps.reports.models import ReportRun, ReportSchedule
from apps.reports.tasks import dispatch_due_reports, generate_report
from apps.scheduler.models import CollectionSchedule
from apps.telemetry.models import LatestNumericTelemetry, NumericTelemetry
from apps.tenancy.models import Tenant
from apps.users.models import User
from apps.workspace.template_catalog import SCHEMA as WORKSPACE_SCHEMA
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.contrib.auth.models import Permission
from django.utils import timezone
from rest_framework.test import APIClient

ONBOARDING = "common_ums.onboarding.v1"
ACTIVATION = "common_ums.activation.v1"
CATALOG = {
    "bms": ["bms.edge", "bms.telemetry"],
    "utility": ["utility.consumption", "utility.production", "utility.equipment"],
    "business": ["business.derived_calculation", "business.emissions"],
    "alerts": ["alerts.monitoring"],
    "notifications": ["notifications.delivery"],
    "maintenance": ["maintenance.work_orders"],
}
SWITCHES = (
    "WORKSPACE_API_ENABLED",
    "UTILITY_ANALYTICS_API_ENABLED",
    "EQUIPMENT_API_ENABLED",
    "BMS_TELEMETRY_API_ENABLED",
    "EDGE_API_ENABLED",
    "ESG_API_ENABLED",
    "ALERT_API_ENABLED",
    "ALERT_MONITORING_ENABLED",
    "MAINTENANCE_API_ENABLED",
    "MAINTENANCE_SCHEDULING_ENABLED",
    "NOTIFICATION_API_ENABLED",
    "NOTIFICATION_ROUTING_ENABLED",
    "NOTIFICATION_DELIVERY_ENABLED",
    "REPORT_API_ENABLED",
)


class Platform:
    """Platform installation with a synthetic vendor key and published product catalog."""

    def __init__(self, settings):
        for name in SWITCHES:
            setattr(settings, name, True)
        settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
        self.admin = User.objects.create_superuser(email="scenario-platform@example.test")
        self.installation = Installation.objects.create()
        self.vendor = Ed25519PrivateKey.generate()
        settings.LICENSE_VERIFICATION_KEYS = json.dumps(
            {"synthetic": base64.b64encode(self.vendor.public_key().public_bytes_raw()).decode()}
        )
        publish_catalog(
            {
                "modules": [{"code": module, "label": module} for module in CATALOG],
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
            actor=self.admin,
        )

    def license(self, tenant_code, modules, *, devices=10, collectors=1):
        tenant = Tenant.objects.get(code=tenant_code)
        now = int(timezone.now().timestamp())
        payload = json.dumps(
            {
                "version": 1,
                "algorithm": "Ed25519",
                "key_id": "synthetic",
                "license_id": str(uuid4()),
                "installation_id": str(self.installation.public_id),
                "tenant_id": str(tenant.public_id),
                "sequence": 1,
                "issued_at": now - 60,
                "not_before": now - 60,
                "expires_at": now + 86400,
                "modules": modules,
                "features": [feature for module in modules for feature in CATALOG[module]],
                "device_capacity": devices,
                "collector_capacity": collectors,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        return {
            "response": {
                "version": 1,
                "payload": base64.b64encode(payload).decode(),
                "signature": base64.b64encode(self.vendor.sign(payload)).decode(),
            }
        }

    def onboard(self, manifest, modules, **license_options):
        """Enroll the tenant, then apply the full manifest with its signed license."""
        apply_onboarding(
            {key: manifest[key] for key in ("schema", "tenant", "organization")}, actor=self.admin
        )
        manifest["license"] = self.license(manifest["tenant"]["code"], modules, **license_options)
        preview = preview_onboarding(manifest, actor=self.admin)
        assert preview["preview"] and preview["readiness"]["collection_active"] is False
        result = apply_onboarding(manifest, actor=self.admin, publish_workspace=True)
        assert result["readiness"]["license"] == "VALID"
        assert (
            apply_onboarding(manifest, actor=self.admin, publish_workspace=True)["created"] is False
        )
        return result


def _headers(result, **extra):
    return {
        "HTTP_X_TENANT_ID": result["tenant"],
        "HTTP_X_ORGANIZATION_ID": result["organization"],
        **extra,
    }


def _client(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def bms_manifest():
    return {
        "schema": ONBOARDING,
        "tenant": {"code": "scenario-bms", "name": "Scenario A BMS"},
        "organization": {"code": "SCNBMS", "name": "Scenario A", "timezone": "Asia/Dhaka"},
        "hierarchy": {
            "units": [{"ref": "concern", "type": "CONCERN", "code": "BLDG", "name": "Buildings"}],
            "sites": [
                {"ref": "campus", "code": "HQ", "name": "Head office", "concern": "@concern"}
            ],
            "locations": [
                {
                    "ref": "tower",
                    "site": "@campus",
                    "code": "T1",
                    "name": "Tower",
                    "type": "building",
                },
                {
                    "ref": "floor3",
                    "site": "@campus",
                    "parent": "@tower",
                    "code": "F3",
                    "name": "Floor 3",
                    "type": "floor",
                },
                {
                    "ref": "floor4",
                    "site": "@campus",
                    "parent": "@tower",
                    "code": "F4",
                    "name": "Floor 4",
                    "type": "floor",
                },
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
            "device_types": [{"ref": "ahu_type", "code": "AHU", "name": "Air handling unit"}],
            "manufacturers": [{"ref": "bms_maker", "code": "SYNBMS", "name": "Synthetic BMS"}],
            "device_models": [
                {
                    "ref": "ahu_model",
                    "manufacturer": "@bms_maker",
                    "device_type": "@ahu_type",
                    "model_number": "AHU-1",
                    "name": "Synthetic AHU controller",
                }
            ],
            "metrics": [
                {
                    "code": "zone_temperature",
                    "name": "Zone temperature",
                    "semantic": "GAUGE",
                    "value_type": "NUMERIC",
                    "unit": "degc",
                },
                {
                    "code": "fan_state",
                    "name": "Fan state",
                    "semantic": "STATE",
                    "value_type": "STATE",
                },
            ],
            "measurements": [
                {
                    "ref": "temp_m",
                    "device_model": "@ahu_model",
                    "metric": "zone_temperature",
                    "metadata": {"alert_max_age_seconds": 900},
                },
                {"ref": "fan_m", "device_model": "@ahu_model", "metric": "fan_state"},
            ],
        },
        "capabilities": {
            "modules": ["alerts", "bms", "notifications"],
            "features": [
                "alerts.monitoring",
                "bms.edge",
                "bms.telemetry",
                "notifications.delivery",
            ],
        },
        "roles": [
            {
                "ref": "facility",
                "code": "FACILITY",
                "name": "Facility engineer",
                "permissions": [
                    "telemetry.view_latestnumerictelemetry",
                    "telemetry.view_numerictelemetry",
                    "telemetry.view_lateststatetelemetry",
                    "alerts.view_alertinstance",
                    "reports.add_reportrun",
                    "reports.view_reportartifact",
                ],
            }
        ],
        "users": [
            {"ref": "engineer", "email": "engineer@scenario-bms.test", "create": True},
            {"ref": "tenant_floor4", "email": "tenant4@scenario-bms.test", "create": True},
        ],
        "memberships": [
            {"user": "@engineer", "role": "@facility"},
            {
                "user": "@tenant_floor4",
                "role": "@facility",
                "scope": "location",
                "target": "@floor4",
            },
        ],
        "devices": [
            {
                "ref": "ahu",
                "code": "AHU-3",
                "name": "AHU floor 3",
                "site": "@campus",
                "location": "@floor3",
                "model": "@ahu_model",
            }
        ],
        "bacnet": [
            {
                "ref": "ahu_controller",
                "device": "@ahu",
                "document": {
                    "controller": {"host": "192.0.2.20", "device_instance": 1001},
                    "points": [
                        {
                            "object_type": 0,
                            "object_instance": 0,
                            "property_identifier": 85,
                            "name": "Zone temperature",
                            "metric": "@temp_m",
                        },
                        {
                            "object_type": 5,
                            "object_instance": 1,
                            "property_identifier": 85,
                            "name": "Fan state",
                            "metric": "@fan_m",
                        },
                    ],
                },
            }
        ],
        "notifications": {
            "channels": [{"ref": "web", "code": "WEB", "name": "In-app", "type": "WEB"}],
            "recipient_groups": [
                {"ref": "facility_team", "name": "Facility team", "members": ["@engineer"]}
            ],
            "preferences": [{"user": "@engineer", "web": True}],
            "routes": [
                {
                    "channel": "@web",
                    "recipient_group": "@facility_team",
                    "event_type": "TRIGGERED",
                    "minimum_severity": "WARNING",
                }
            ],
        },
        "report_definitions": [
            {
                "ref": "bms_history",
                "code": "BMS_HISTORY",
                "name": "Zone temperature history",
                "handler": "bms.device_history.v1",
                "formats": ["CSV", "XLSX"],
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
                    "code": "environment",
                    "label": "Environment",
                    "widgets": [
                        {
                            "group": "device",
                            "code": "temperature",
                            "label": "Temperature",
                            "kind": "kpi",
                            "device": "@ahu",
                            "metric": "@temp_m",
                        },
                        {
                            "group": "device",
                            "code": "trend",
                            "label": "Temperature trend",
                            "kind": "line",
                            "device": "@ahu",
                            "metric": "@temp_m",
                        },
                        {
                            "group": "operations",
                            "code": "alarms",
                            "label": "Alarms",
                            "kind": "active_alerts",
                            "filters": {"lookback_hours": 24},
                        },
                    ],
                }
            ],
        },
    }


def _scenario_a(platform, settings, tmp_path):
    manifest = bms_manifest()
    result = platform.onboard(manifest, ["alerts", "bms", "notifications"], collectors=1)
    refs = result["references"]
    engineer = User.objects.get(email="engineer@scenario-bms.test")
    activation = {
        "schema": ACTIVATION,
        "organization": result["organization"],
        "edge": [
            {
                "ref": "edge1",
                "site": "@campus",
                "name": "Tower collector",
                "controllers": ["@ahu_controller"],
            }
        ],
        "alerts": {
            "numeric": [
                {
                    "ref": "hot_zone",
                    "document": {
                        "code": "HOT_ZONE",
                        "name": "Hot zone",
                        "device": refs["ahu"],
                        "metric": refs["temp_m"],
                        "severity": "WARNING",
                        "operator": "GT",
                        "threshold": "28",
                        "clear_operator": "LT",
                        "clear_threshold": "26",
                        "duration_seconds": 0,
                        "clear_duration_seconds": 0,
                    },
                }
            ]
        },
        "schedules": [
            {
                "ref": "daily_history",
                "definition": "@bms_history",
                "name": "Daily zone history",
                "expression": "0 6 * * *",
                "zone": "Asia/Dhaka",
                "output_format": "CSV",
                "parameters": {"device": refs["ahu"], "metric": refs["temp_m"]},
                "lookback_hours": 24,
                "execution_user": "@engineer",
            }
        ],
    }
    preview = preview_activation(activation, actor=platform.admin)
    assert preview["preview"] is True and "collector_credentials" not in preview
    assert not EdgeCollector.objects.exists() and not AlertRule.objects.exists()
    activated = activate_onboarding(activation, actor=platform.admin)
    token = activated["collector_credentials"]["edge1"]
    assert token not in json.dumps(
        OnboardingRevision.objects.get(public_id=activated["revision"]).actions
    )
    assert activated["status"]["active_schedules"] == 1
    assert activate_onboarding(activation, actor=platform.admin)["collector_credentials"] == {}

    # The synthetic collector pulls, acknowledges and delivers telemetry through the router.
    collector = EdgeCollector.objects.get(public_id=activated["references"]["edge1"])
    edge = APIClient()
    edge_headers = {"HTTP_AUTHORIZATION": f"Edge {token}", "secure": True}
    root = f"/api/v1/edge/v1/{collector.public_id}"
    assert edge.post(f"{root}/heartbeat/", **edge_headers).status_code == 204
    revision = edge.get(f"{root}/configuration/", **edge_headers).json()["revision"]
    assert (
        edge.post(
            f"{root}/acknowledgment/", {"revision": revision}, format="json", **edge_headers
        ).status_code
        == 204
    )
    status = activate_onboarding(activation, actor=platform.admin)["status"]
    assert status["collectors"][0]["acknowledged"] is True
    point = BacnetPoint.objects.get(controller__public_id=refs["ahu_controller"], object_instance=0)
    batch = {
        "batch_id": str(uuid4()),
        "revision": revision,
        "observations": [
            {
                "point_id": str(point.public_id),
                "observed_at": timezone.now().isoformat(),
                "quality": "GOOD",
                "value": 30.5,
            }
        ],
    }
    accepted = edge.post(f"{root}/batches/", batch, format="json", **edge_headers)
    assert accepted.status_code == 200 and accepted.json()["inserted"] == 1

    # Dashboards, alerts, notifications and private scheduled reports for the engineer.
    client = _client(engineer)
    headers = _headers(result)
    navigation = client.get("/api/v1/workspace/navigation/", **headers).json()["items"]
    assert [item["code"] for item in navigation] == ["template.environment"]
    kpi = client.get("/api/v1/workspace/dashboards/environment/widgets/temperature/", **headers)
    assert kpi.status_code == 200 and kpi.json()["results"][0]["value"] == 30.5
    rule = AlertRule.objects.get(organization__public_id=result["organization"], code="HOT_ZONE")
    evaluate_numeric_alert(result["tenant"], str(rule.public_id))
    alert = AlertInstance.objects.get(rule=rule)
    assert alert.status == "OPEN"
    assert route_recent_occurrences() >= 1
    assert dispatch_pending() >= 1
    inbox = client.get("/api/v1/notifications/inbox/", **headers).json()["results"]
    assert len(inbox) == 1
    alarms = client.get(
        "/api/v1/workspace/operations-dashboards/environment/widgets/alarms/", **headers
    )
    assert alarms.json()["counts"] == {"active": 1}
    schedule = ReportSchedule.objects.get(public_id=activated["references"]["daily_history"])
    ReportSchedule.objects.filter(pk=schedule.pk).update(next_run_at=timezone.now())
    assert dispatch_due_reports() == 1
    run = ReportRun.objects.get(schedule=schedule)
    assert run.requested_by == engineer
    generate_report(run.pk, result["tenant"])
    run.refresh_from_db()
    assert run.status == "SUCCEEDED"
    progress = client.get(f"/api/v1/reports/runs/{run.public_id}/", **headers).json()
    download = client.get(f"/api/v1/reports/artifacts/{progress['artifact_id']}/", **headers)
    assert download.status_code == 200 and b"30.5" in b"".join(download.streaming_content)

    # Hierarchical scope: a floor 4 user sees no floor 3 widgets or data.
    floor4 = _client(User.objects.get(email="tenant4@scenario-bms.test"))
    location = _headers(result, HTTP_X_SITE_ID=refs["campus"], HTTP_X_LOCATION_ID=refs["floor4"])
    assert floor4.get("/api/v1/workspace/dashboards/", **location).json()["dashboards"] == []
    assert (
        floor4.get(
            "/api/v1/workspace/dashboards/environment/widgets/temperature/", **location
        ).status_code
        == 404
    )
    return result, engineer, client, headers, artifact_id(progress)


def artifact_id(progress):
    return progress["artifact_id"]


def utility_manifest():
    incremental = {"incremental": {"interval_seconds": 3600}}
    return {
        "schema": ONBOARDING,
        "tenant": {"code": "scenario-utility", "name": "Scenario B Utility"},
        "organization": {"code": "SCNUTIL", "name": "Scenario B"},
        "hierarchy": {
            "units": [
                {"ref": "group", "type": "GROUP", "code": "GRP", "name": "Group"},
                {
                    "ref": "textiles",
                    "type": "CONCERN",
                    "code": "TEX",
                    "name": "Textiles",
                    "parent": "@group",
                },
                {
                    "ref": "dyeing",
                    "type": "CONCERN",
                    "code": "DYE",
                    "name": "Dyeing",
                    "parent": "@group",
                },
            ],
            "sites": [
                {"ref": "factory_a", "code": "FA", "name": "Factory A", "concern": "@textiles"},
                {"ref": "factory_b", "code": "FB", "name": "Factory B", "concern": "@dyeing"},
            ],
            "locations": [
                {
                    "ref": "powerhouse",
                    "site": "@factory_a",
                    "code": "PH",
                    "name": "Power house",
                    "type": "building",
                },
            ],
        },
        "catalog": {
            "units": [
                {"code": "kwh", "name": "Kilowatt-hour", "symbol": "kWh", "dimension": "energy"},
                {"code": "kg", "name": "Kilogram", "symbol": "kg", "dimension": "mass"},
                {"code": "h", "name": "Hour", "symbol": "h", "dimension": "time"},
                {"code": "kwh/kg", "name": "Energy intensity", "symbol": "kWh/kg"},
                {"code": "kg_co2e", "name": "kg CO2e", "symbol": "kgCO2e", "dimension": "co2e"},
            ],
            "device_types": [{"ref": "meter_type", "code": "UMETER", "name": "Utility meter"}],
            "manufacturers": [{"ref": "maker", "code": "SYNUTIL", "name": "Synthetic utility"}],
            "device_models": [
                {
                    "ref": "meter_model",
                    "manufacturer": "@maker",
                    "device_type": "@meter_type",
                    "model_number": "UM-1",
                    "name": "Synthetic meter",
                }
            ],
            "metrics": [
                {
                    "code": "u_energy",
                    "name": "Energy",
                    "semantic": "INCREMENTAL",
                    "value_type": "NUMERIC",
                    "unit": "kwh",
                },
                {
                    "code": "u_output",
                    "name": "Output",
                    "semantic": "INCREMENTAL",
                    "value_type": "NUMERIC",
                    "unit": "kg",
                },
                {
                    "code": "u_hours",
                    "name": "Operating hours",
                    "semantic": "COUNTER",
                    "value_type": "NUMERIC",
                    "unit": "h",
                },
            ],
            "measurements": [
                {
                    "ref": "energy_m",
                    "device_model": "@meter_model",
                    "metric": "u_energy",
                    "metadata": {
                        "utility_role": "consumption",
                        "alert_max_age_seconds": 7200,
                        **incremental,
                    },
                },
                {
                    "ref": "output_m",
                    "device_model": "@meter_model",
                    "metric": "u_output",
                    "metadata": {"utility_role": "production", **incremental},
                },
                {"ref": "hours_m", "device_model": "@meter_model", "metric": "u_hours"},
            ],
        },
        "collection": {
            "capabilities": [{"device_model": "@meter_model", "protocol": "MODBUS_TCP"}],
            "profiles": [
                {
                    "ref": "meter_profile",
                    "code": "UMETER_POLL",
                    "name": "Meter polling",
                    "interval_seconds": 30,
                    "measurements": ["@energy_m", "@output_m"],
                }
            ],
            "mappings": [
                {
                    "ref": "energy_register",
                    "protocol": "MODBUS",
                    "measurement": "@energy_m",
                    "fields": {
                        "function_code": 3,
                        "address": 100,
                        "register_count": 2,
                        "data_type": "FLOAT32",
                    },
                },
                {
                    "ref": "output_register",
                    "protocol": "MODBUS",
                    "measurement": "@output_m",
                    "fields": {
                        "function_code": 3,
                        "address": 102,
                        "register_count": 2,
                        "data_type": "FLOAT32",
                    },
                },
            ],
        },
        "capabilities": {
            "modules": ["alerts", "business", "maintenance", "notifications", "utility"],
            "features": sorted(
                CATALOG["utility"]
                + CATALOG["business"]
                + CATALOG["alerts"]
                + CATALOG["notifications"]
                + CATALOG["maintenance"]
            ),
        },
        "roles": [
            {
                "ref": "operator",
                "code": "OPERATOR",
                "name": "Plant operator",
                "permissions": [
                    "telemetry.view_numerictelemetry",
                    "telemetry.view_latestnumerictelemetry",
                    "configuration.view_equipmentasset",
                    "alerts.view_alertinstance",
                    "maintenance.view_workorder",
                ],
            },
            {
                "ref": "analyst",
                "code": "ANALYST",
                "name": "Energy analyst",
                "permissions": [
                    "telemetry.view_numerictelemetry",
                    "configuration.view_equipmentasset",
                    "business.view_derivedmetric",
                    "business.view_emissioninventoryresult",
                    "alerts.view_alertinstance",
                    "reports.add_reportrun",
                    "reports.view_reportartifact",
                ],
            },
        ],
        "users": [
            {"ref": "operator_a", "email": "operator@scenario-utility.test", "create": True},
            {"ref": "energy_analyst", "email": "analyst@scenario-utility.test", "create": True},
        ],
        "memberships": [
            {"user": "@operator_a", "role": "@operator", "scope": "site", "target": "@factory_a"},
            {"user": "@energy_analyst", "role": "@analyst"},
        ],
        "equipment_catalog": {
            "utilities": ["ELECTRICITY", "STEAM"],
            "templates": [
                {
                    "code": "METERED-PLANT",
                    "name": "Metered plant",
                    "kind": "GAS_GENERATOR",
                    "device_model": "@meter_model",
                    "profile": None,
                    "roles": {
                        "energy": {"required": True, "semantic": "INCREMENTAL", "unit": "kwh"},
                        "output": {"required": True, "semantic": "INCREMENTAL", "unit": "kg"},
                        "operating_hours": {"required": False, "semantic": "COUNTER", "unit": "h"},
                    },
                }
            ],
        },
        "devices": [
            {
                "ref": "genset",
                "code": "GEN-1",
                "name": "Gas genset",
                "site": "@factory_a",
                "location": "@powerhouse",
                "model": "@meter_model",
            },
            {
                "ref": "boiler",
                "code": "BLR-1",
                "name": "Steam boiler",
                "site": "@factory_b",
                "model": "@meter_model",
            },
        ],
        "protocols": [
            {
                "ref": "genset_modbus",
                "device": "@genset",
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
                    "mappings": ["@energy_register", "@output_register"],
                },
            }
        ],
        "equipment": [
            {
                "ref": "genset_asset",
                "document": {
                    "device": "@genset",
                    "template": "@template_metered_plant",
                    "system": {
                        "code": "power",
                        "name": "Power generation",
                        "utility": "@utility_electricity",
                        "location": "@powerhouse",
                    },
                    "measurements": {
                        "energy": {"device": "@genset", "metric": "@energy_m"},
                        "output": {"device": "@genset", "metric": "@output_m"},
                        "operating_hours": {"device": "@genset", "metric": "@hours_m"},
                    },
                },
            },
            {
                "ref": "boiler_asset",
                "document": {
                    "device": "@boiler",
                    "template": "@template_metered_plant",
                    "system": {
                        "code": "steam",
                        "name": "Steam generation",
                        "utility": "@utility_steam",
                        "location": None,
                    },
                    "measurements": {
                        "energy": {"device": "@boiler", "metric": "@energy_m"},
                        "output": {"device": "@boiler", "metric": "@output_m"},
                    },
                },
            },
        ],
        "indicators": [
            {
                "ref": "genset_intensity",
                "document": {
                    "code": "genset_intensity",
                    "name": "Genset intensity",
                    "unit": "kwh/kg",
                    "expression": "energy / output",
                    "valid_from": "2025-01-01T00:00:00+00:00",
                    "inputs": {
                        "energy": {"asset": "@genset_asset", "role": "energy"},
                        "output": {"asset": "@genset_asset", "role": "output"},
                    },
                },
            }
        ],
        "rollups": [
            {
                "ref": "org_energy",
                "document": {
                    "code": "org_energy",
                    "utility": "@utility_electricity",
                    "operation": "consumption",
                    "unit": "kwh",
                    "scope": {"kind": "organization", "id": "@organization"},
                    "meters": [
                        {"boundary": ["factory_a"], "device": "@genset", "metric": "@energy_m"},
                        {"boundary": ["factory_b"], "device": "@boiler", "metric": "@energy_m"},
                    ],
                },
            },
            {
                "ref": "org_output",
                "document": {
                    "code": "org_output",
                    "utility": "@utility_electricity",
                    "operation": "production",
                    "unit": "kg",
                    "scope": {"kind": "organization", "id": "@organization"},
                    "meters": [
                        {"boundary": ["factory_a"], "device": "@genset", "metric": "@output_m"}
                    ],
                },
            },
        ],
        "emissions": {
            "factors": [
                {
                    "ref": "grid_factor",
                    "utility": "@utility_electricity",
                    "name": "Synthetic grid factor",
                    "factor": "0.5",
                    "input_unit": "kwh",
                    "output_unit": "kg_co2e",
                    "valid_from": "2025-01-01",
                    "valid_to": None,
                    "source": "Synthetic acceptance source",
                }
            ],
            "inventories": [
                {
                    "ref": "scope2",
                    "document": {
                        "code": "scope2",
                        "scope": "2",
                        "method": "location_based",
                        "category": "electricity",
                        "activities": [{"rollup": "@org_energy", "factor": "@grid_factor"}],
                        "production": "@org_output",
                        "target": None,
                    },
                }
            ],
        },
        "notifications": {
            "channels": [{"ref": "web", "code": "WEB", "name": "In-app", "type": "WEB"}],
            "recipient_groups": [
                {"ref": "operators", "name": "Operators", "members": ["@operator_a"]}
            ],
            "preferences": [
                {"user": "@operator_a", "web": True},
                {"user": "@energy_analyst", "web": True},
            ],
            "templates": [
                {
                    "ref": "open_template",
                    "code": "OPEN",
                    "event_type": "TRIGGERED",
                    "subject": "$severity: $title",
                    "body": "$message",
                }
            ],
            "routes": [
                {
                    "channel": "@web",
                    "recipient_group": "@operators",
                    "template": "@open_template",
                    "event_type": "TRIGGERED",
                    "minimum_severity": "WARNING",
                },
                {
                    "channel": "@web",
                    "recipient_user": "@energy_analyst",
                    "event_type": "TRIGGERED",
                    "minimum_severity": "WARNING",
                    "delay_seconds": 900,
                    "suppress_if_acknowledged": True,
                },
            ],
        },
        "report_definitions": [
            {
                "ref": "energy_report",
                "code": "ENERGY_PERIOD",
                "name": "Organization energy",
                "handler": "utility.rollup_period.v1",
                "formats": ["CSV", "PDF"],
                "parameters": [
                    {"key": "revision", "type": "STRING", "required": True},
                    {"key": "start", "type": "DATETIME", "required": True},
                    {"key": "end", "type": "DATETIME", "required": True},
                ],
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
                },
                {
                    "template": "steam",
                    "version": 1,
                    "code": "steam",
                    "label": "Steam",
                    "widgets": [
                        {
                            "group": "device",
                            "code": "boiler_energy",
                            "label": "Boiler energy",
                            "kind": "consumption",
                            "device": "@boiler",
                            "metric": "@energy_m",
                        }
                    ],
                },
                {
                    "template": "executive",
                    "version": 1,
                    "code": "executive",
                    "label": "Executive",
                    "widgets": [
                        {
                            "group": "analytics",
                            "code": "energy_total",
                            "label": "Energy",
                            "kind": "rollup_total",
                            "revision": "@org_energy",
                        },
                        {
                            "group": "analytics",
                            "code": "carbon",
                            "label": "Scope 2",
                            "kind": "emissions",
                            "revision": "@scope2",
                        },
                        {
                            "group": "indicator",
                            "code": "intensity",
                            "label": "Intensity",
                            "kind": "indicator",
                            "formula": "@genset_intensity",
                        },
                    ],
                },
                {
                    "template": "maintenance_work_orders",
                    "version": 1,
                    "code": "maintenance",
                    "label": "Maintenance",
                    "widgets": [
                        {
                            "group": "operations",
                            "code": "open_orders",
                            "label": "Open orders",
                            "kind": "open_work_orders",
                            "filters": {"lookback_hours": 24},
                        }
                    ],
                },
            ],
        },
    }


def _reading(device, measurement_id, at, value, ownership, *, latest=False):
    measurement = device.device_model.model_metrics.get(public_id=measurement_id)
    NumericTelemetry.objects.create(
        device=device,
        device_model_metric=measurement,
        observed_at=at,
        value=value,
        quality="GOOD",
        source_protocol="MODBUS_TCP",
        event_key=hashlib.sha256(
            f"{device.pk}:{measurement_id}:{at.isoformat()}".encode()
        ).hexdigest()[:40],
        ingestion_batch_id=1,
        **ownership,
    )
    if latest:
        LatestNumericTelemetry.objects.update_or_create(
            device=device,
            device_model_metric=measurement,
            defaults={
                **ownership,
                "observed_at": at,
                "value": value,
                "quality": "GOOD",
                "source_protocol": "MODBUS_TCP",
            },
        )


def _scenario_b(platform, settings, tmp_path):
    manifest = utility_manifest()
    result = platform.onboard(
        manifest, ["alerts", "business", "maintenance", "notifications", "utility"]
    )
    refs = result["references"]
    genset = Device.objects.get(public_id=refs["genset"])
    boiler = Device.objects.get(public_id=refs["boiler"])
    assert result["readiness"]["collection_active"] is False
    configured = {entry["asset"]: entry for entry in result["readiness"]["equipment"]}
    assert configured[refs["genset_asset"]]["roles"]["energy"] == "COMMISSIONING_PUBLISHED"

    def ownership(device):
        return {
            "observed_tenant_id": result["tenant"],
            "observed_organization_id": result["organization"],
            "observed_site_id": str(device.site.public_id),
            "observed_location_id": str(device.location.public_id) if device.location_id else None,
        }

    now = timezone.now().replace(minute=0, second=0, microsecond=0)
    start = now - timedelta(hours=1)
    _reading(genset, refs["energy_m"], now, 96, ownership(genset), latest=True)
    _reading(genset, refs["output_m"], now, 12, ownership(genset))
    _reading(boiler, refs["energy_m"], now, 40, ownership(boiler))
    _reading(
        genset,
        refs["hours_m"],
        timezone.now() - timedelta(seconds=30),
        100,
        ownership(genset),
        latest=True,
    )

    analyst = User.objects.get(email="analyst@scenario-utility.test")
    operator = User.objects.get(email="operator@scenario-utility.test")
    activation = {
        "schema": ACTIVATION,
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
        "maintenance": {
            "runtime": [
                {
                    "ref": "genset_service",
                    "document": {
                        "asset": refs["genset_asset"],
                        "code": "GENSET_SERVICE",
                        "title": "Genset service",
                        "runtime_role": "operating_hours",
                        "runtime_threshold": "1.5",
                        "max_age_seconds": 600,
                        "max_gap_seconds": 3600,
                        "modulus": None,
                        "wrap_band": None,
                        "evaluation_actor": str(operator.public_id),
                        "checklist": ["Inspect spark plugs"],
                    },
                }
            ],
            "time": [
                {
                    "ref": "boiler_inspection",
                    "document": {
                        "asset": refs["boiler_asset"],
                        "code": "BOILER_INSPECTION",
                        "title": "Boiler inspection",
                        "anchor": (now + timedelta(days=30)).isoformat(),
                        "interval_days": 30,
                        "checklist": [],
                    },
                }
            ],
        },
        "schedules": [
            {
                "ref": "hourly_energy",
                "definition": "@energy_report",
                "name": "Hourly energy",
                "expression": "0 * * * *",
                "zone": "UTC",
                "output_format": "CSV",
                "parameters": {"revision": refs["org_energy"]},
                "lookback_hours": 1,
                "execution_user": "@energy_analyst",
            }
        ],
    }
    activated = activate_onboarding(activation, actor=platform.admin)
    assert activated["status"] == {
        "collectors": [],
        "active_alert_rules": 1,
        "active_maintenance_plans": 2,
        "active_collection_schedules": 0,
        "active_schedules": 1,
    }
    again = activate_onboarding(activation, actor=platform.admin)
    assert again["version"] == activated["version"], "Unchanged activation must not add a revision."

    # Staged polling is activated only by an explicit, audited, idempotent request.
    polling = {
        "schema": ACTIVATION,
        "organization": result["organization"],
        "collection": [{"ref": "genset_polling", "device": "@genset"}],
    }
    preview = preview_activation(polling, actor=platform.admin)
    assert preview["status"]["active_collection_schedules"] == 1
    assert not CollectionSchedule.objects.filter(device=genset, is_active=True).exists()
    started = activate_onboarding(polling, actor=platform.admin)
    assert started["status"]["active_collection_schedules"] == 1
    assert {action["action"] for action in started["actions"]} == {"ACTIVATED"}
    assert activate_onboarding(polling, actor=platform.admin)["version"] == started["version"]
    stopped = activate_onboarding(
        {
            "schema": ACTIVATION,
            "organization": result["organization"],
            "deactivate": {"collection": ["@genset"]},
        },
        actor=platform.admin,
    )
    assert stopped["status"]["active_collection_schedules"] == 0
    assert not genset.endpoints.filter(is_active=True).exists()

    period = {"start": start.isoformat(), "end": now.isoformat()}
    analyst_client, operator_client = _client(analyst), _client(operator)
    headers = _headers(result)
    energy = analyst_client.get(
        "/api/v1/workspace/dashboards/electricity/widgets/genset_energy/", period, **headers
    )
    assert energy.status_code == 200 and Decimal(energy.json()["quantity"]) == 96
    intensity = analyst_client.get(
        "/api/v1/workspace/equipment-analytics-dashboards/electricity/widgets/genset_intensity/",
        period,
        **headers,
    )
    assert Decimal(intensity.json()["value"]) == 8
    rollup = analyst_client.get(
        "/api/v1/workspace/analytics-dashboards/executive/widgets/energy_total/", period, **headers
    )
    assert rollup.status_code == 200 and Decimal(rollup.json()["quantity"]) == 136
    executive = {
        item["code"]
        for item in analyst_client.get("/api/v1/workspace/navigation/", **headers).json()["items"]
    }
    assert {"template.executive", "template.electricity", "template.steam"} <= executive

    # The Factory A operator sees Factory A equipment only and no organization-wide views.
    site_a = _headers(result, HTTP_X_SITE_ID=refs["factory_a"])
    visible = {
        d["code"]
        for d in operator_client.get("/api/v1/workspace/dashboards/", **site_a).json()["dashboards"]
    }
    assert visible == {"electricity"}
    assert (
        operator_client.get(
            "/api/v1/workspace/dashboards/steam/widgets/boiler_energy/", period, **site_a
        ).status_code
        == 404
    )
    operator_nav = {
        item["code"]
        for item in operator_client.get("/api/v1/workspace/navigation/", **site_a).json()["items"]
    }
    assert "template.executive" not in operator_nav

    # Alert evaluation, routing to the operator group and a deferred escalation tier.
    rule = AlertRule.objects.get(organization__public_id=result["organization"], code="HIGH_ENERGY")
    evaluate_numeric_alert(result["tenant"], str(rule.public_id))
    assert AlertInstance.objects.get(rule=rule).status == "OPEN"
    route_recent_occurrences()
    dispatch_pending()
    deliveries = NotificationDelivery.objects.filter(alert__rule=rule)
    assert (
        deliveries.filter(recipient_user=operator, scheduled_for__lte=timezone.now()).count() == 1
    )
    escalation = deliveries.get(recipient_user=analyst)
    assert escalation.scheduled_for > timezone.now() and escalation.suppress_if_acknowledged
    inbox = operator_client.get("/api/v1/notifications/inbox/", **site_a).json()["results"]
    assert inbox and inbox[0]["subject"] == "WARNING: High genset energy"

    # Runtime maintenance creates one work order once the counter passes its threshold.
    plan = MaintenancePlan.objects.get(public_id=activated["references"]["genset_service"])
    sample = timezone.now()
    _reading(genset, refs["hours_m"], sample, 102, ownership(genset), latest=True)
    order = schedule_due_plan(result["tenant"], plan.public_id, now=sample + timedelta(seconds=10))
    assert order is not None and WorkOrder.objects.filter(plan=plan).count() == 1
    orders = operator_client.get(
        "/api/v1/maintenance/work-orders/", {"asset": refs["genset_asset"]}, **site_a
    ).json()["results"]
    assert [row["id"] for row in orders] == [str(order.public_id)]
    widget = operator_client.get(
        "/api/v1/workspace/operations-dashboards/maintenance/widgets/open_orders/", **site_a
    )
    assert widget.status_code == 200 and widget.json()["counts"] == {"open": 1}

    # Scheduled reporting runs as the declared analyst and stays private.
    schedule = ReportSchedule.objects.get(public_id=activated["references"]["hourly_energy"])
    ReportSchedule.objects.filter(pk=schedule.pk).update(next_run_at=now)
    assert dispatch_due_reports() == 1
    run = ReportRun.objects.get(schedule=schedule)
    generate_report(run.pk, result["tenant"])
    progress = analyst_client.get(f"/api/v1/reports/runs/{run.public_id}/", **headers).json()
    download = analyst_client.get(
        f"/api/v1/reports/artifacts/{progress['artifact_id']}/", **headers
    )
    assert download.status_code == 200 and b"136" in b"".join(download.streaming_content)
    assert operator_client.get(
        f"/api/v1/reports/artifacts/{progress['artifact_id']}/", **headers
    ).status_code in (403, 404)

    # Revoking the analyst's emissions grant hides the ESG widget but not unrelated ones.
    role = analyst.organization_memberships.get().role
    role.permissions.remove(Permission.objects.get(codename="view_emissioninventoryresult"))
    widgets = {
        w["code"]
        for d in analyst_client.get("/api/v1/workspace/analytics-dashboards/", **headers).json()[
            "dashboards"
        ]
        for w in d["widgets"]
    }
    assert widgets == {"energy_total"}
    role.permissions.add(Permission.objects.get(codename="view_emissioninventoryresult"))
    return result, analyst_client, headers, progress["artifact_id"]


@pytest.mark.postgres
@pytest.mark.django_db
def test_synthetic_customers_onboard_activate_and_remain_isolated(settings, tmp_path):
    settings.OBJECT_STORAGE_BACKEND = "local"
    settings.REPORT_STORAGE_ROOT = tmp_path
    platform = Platform(settings)
    a, _, a_client, a_headers, a_artifact = _scenario_a(platform, settings, tmp_path)
    b, b_client, b_headers, b_artifact = _scenario_b(platform, settings, tmp_path)

    # Neither customer's users can reach the other's tenant, dashboards or artifacts.
    assert a_client.get("/api/v1/workspace/dashboards/", **b_headers).status_code == 403
    assert b_client.get("/api/v1/workspace/dashboards/", **a_headers).status_code == 403
    assert a_client.get(f"/api/v1/reports/artifacts/{b_artifact}/", **a_headers).status_code == 404
    assert b_client.get(f"/api/v1/reports/artifacts/{a_artifact}/", **b_headers).status_code == 404
    mixed = {**a_headers, "HTTP_X_ORGANIZATION_ID": b["organization"]}
    assert a_client.get("/api/v1/workspace/navigation/", **mixed).status_code in (403, 404)
    assert OnboardingRevision.objects.filter(organization__public_id=a["organization"]).count() >= 2
