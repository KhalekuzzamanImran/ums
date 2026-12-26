import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from io import StringIO
from uuid import uuid4

import pytest
from apps.business.models import EmissionFactor, EmissionInventoryResult, EmissionInventoryRevision
from apps.business.services.emissions import factor_covers_period, publish_emission_inventory
from apps.business.services.utility_rollups import configure_utility_rollup
from apps.business.tasks import calculate_emissions
from apps.capabilities.services import configure_tenant, publish_catalog
from apps.catalog.models import Unit, Utility
from apps.licensing.entitlements import LicenseEvaluation
from apps.licensing.verification import VerifiedLicense
from apps.metrics.models import DeviceModelMetric, Metric
from apps.organizations.models import OrganizationMembership, Role
from apps.reports.models import ReportDefinition, ReportParameter
from apps.reports.services.access import open_artifact, report_run_status
from apps.reports.services.interactive import request_report
from apps.reports.tasks import generate_report
from apps.telemetry.models import NumericTelemetry
from apps.tenancy.models import TenantMembership
from apps.users.models import User
from apps.workspace.services import save_workspace
from django.contrib.auth.models import Permission
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.core.management import call_command
from django.urls import reverse
from rest_framework.test import APIClient

from .test_worker_tenant_scope import resources as resources


def test_factor_validity_requires_a_single_version_for_the_entire_period():
    factor = {"valid_from": "2025-01-01", "valid_to": "2025-01-02"}
    start = datetime(2025, 1, 1, tzinfo=UTC)
    assert factor_covers_period(factor, start, start + timedelta(days=1))
    assert not factor_covers_period(factor, start, start + timedelta(days=1, microseconds=1))


@pytest.mark.postgres
@pytest.mark.django_db
def test_emission_inventory_factor_versions_rollup_authorization_and_report(
    resources,
    settings,
    monkeypatch,
    tmp_path,
):
    settings.ESG_API_ENABLED = True
    settings.WORKSPACE_API_ENABLED = True
    settings.UTILITY_ANALYTICS_API_ENABLED = True
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    settings.OBJECT_STORAGE_BACKEND = "local"
    settings.REPORT_STORAGE_ROOT = tmp_path
    (tenant, foreign), (endpoint, foreign_endpoint) = resources
    device, org = endpoint.device, endpoint.device.organization
    admin = User.objects.create_superuser(email="esg-admin@example.test")
    reader = User.objects.create_user(email="esg-reader@example.test")
    TenantMembership.objects.create(tenant=tenant, user=reader, status="ACTIVE")
    role = Role.objects.create(organization=org, code="ESG", name="Sustainability")
    for permission in (
        "view_numerictelemetry",
        "view_emissioninventoryresult",
        "add_reportrun",
        "view_reportartifact",
    ):
        role.permissions.add(Permission.objects.get(codename=permission))
    OrganizationMembership.objects.create(user=reader, organization=org, role=role)
    features = {"business.emissions", "utility.consumption", "utility.production"}
    publish_catalog(
        {
            "modules": [
                {"code": "utility", "label": "Utility"},
                {"code": "business", "label": "Business"},
            ],
            "features": [
                {"code": code, "label": code, "module": code.split(".")[0]}
                for code in sorted(features)
            ],
        },
        actor=admin,
    )
    configure_tenant(
        tenant.public_id, actor=admin, modules=["utility", "business"], features=sorted(features)
    )
    valid = VerifiedLicense(
        license_id=uuid4(),
        tenant_id=tenant.public_id,
        sequence=1,
        issued_at=0,
        not_before=0,
        expires_at=3600,
        modules=frozenset({"utility", "business"}),
        features=frozenset(features),
        device_capacity=2,
        collector_capacity=0,
    )
    monkeypatch.setattr(
        "apps.licensing.entitlements.evaluate_license", lambda _: LicenseEvaluation("VALID", valid)
    )
    scope = {"kind": "organization", "id": str(org.public_id)}
    utility = Utility.objects.create(code="ELECTRICITY", name="Electricity")
    start = datetime(2025, 1, 1, tzinfo=UTC)
    end = start + timedelta(hours=1)
    rollups = {}
    for row_id, (operation, unit_code, value) in enumerate(
        (("consumption", "kwh", 12), ("production", "kg", 4)), 1
    ):
        unit = Unit.objects.create(code=unit_code, name=unit_code, symbol=unit_code)
        metric = DeviceModelMetric.objects.create(
            device_model=device.device_model,
            metric=Metric.objects.create(
                code=operation,
                name=operation,
                semantic="INCREMENTAL",
                value_type="NUMERIC",
                canonical_unit=unit,
            ),
            metadata={"utility_role": operation, "incremental": {"interval_seconds": 3600}},
        )
        NumericTelemetry.objects.create(
            id=row_id,
            device=device,
            device_model_metric=metric,
            observed_at=end,
            observed_tenant_id=tenant.public_id,
            observed_organization_id=org.public_id,
            observed_site_id=device.site.public_id,
            source_protocol="SNMP",
            value=value,
            event_key=operation,
            quality="GOOD",
            ingestion_batch_id=1,
        )
        definition = {
            "code": operation,
            "utility": str(utility.public_id),
            "operation": operation,
            "unit": unit_code,
            "scope": scope,
            "meters": [
                {
                    "device": str(device.public_id),
                    "metric": str(metric.public_id),
                    "boundary": [operation],
                }
            ],
        }
        rollups[operation] = configure_utility_rollup(
            definition,
            actor=admin,
            organization_id=org.public_id,
            publish=True,
        )["id"]
    co2e = Unit.objects.create(
        code="kg_co2e", name="Kilograms CO2e", symbol="kgCO2e", dimension="co2e"
    )
    factor = EmissionFactor.objects.create(
        organization=org,
        utility=utility,
        name="Fixture only",
        factor=Decimal("0.5"),
        input_unit=Unit.objects.get(code="kwh"),
        output_unit=co2e,
        valid_from=date(2025, 1, 1),
        valid_to=date(2025, 2, 1),
        source="Synthetic test source",
    )
    manifest = {
        "code": "plant_emissions",
        "scope": "2",
        "method": "location_based",
        "category": "electricity",
        "activities": [{"rollup": rollups["consumption"], "factor": str(factor.public_id)}],
        "production": rollups["production"],
        "target": {"start": start.isoformat(), "end": end.isoformat(), "maximum": "5"},
    }
    path = tmp_path / "esg.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    args = (str(path), "--actor", str(admin.public_id), "--organization", str(org.public_id))
    call_command("configure_emission_inventory", *args, stdout=StringIO())
    assert not EmissionInventoryRevision.objects.exists()
    with pytest.raises(ValueError, match="overlapping"):
        publish_emission_inventory(
            {**manifest, "activities": manifest["activities"] * 2},
            actor=admin,
            organization_id=org.public_id,
            publish=True,
        )
    with pytest.raises(ObjectDoesNotExist):
        publish_emission_inventory(
            manifest,
            actor=admin,
            organization_id=foreign_endpoint.device.organization.public_id,
            publish=True,
        )
    call_command("configure_emission_inventory", *args, "--publish", stdout=StringIO())
    revision = EmissionInventoryRevision.objects.get()
    route = reverse("emission-inventory-results", args=[revision.public_id])
    client = APIClient()
    client.force_authenticate(reader)
    headers = {
        "HTTP_X_TENANT_ID": str(tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(org.public_id),
    }
    period = {"start": start.isoformat(), "end": end.isoformat()}
    assert client.post(route, period, format="json", **headers).status_code == 404
    role.permissions.add(Permission.objects.get(codename="add_emissioninventoryresult"))
    factor.factor = Decimal("0.75")
    factor.save(update_fields=["factor"])
    response = client.post(route, period, format="json", **headers)
    assert response.status_code == 200, response.json()
    data = response.json()
    task_args = (
        str(tenant.public_id),
        str(org.public_id),
        str(revision.public_id),
        str(reader.public_id),
        period["start"],
        period["end"],
    )
    assert calculate_emissions(*task_args) is None
    settings.ESG_SCHEDULING_ENABLED = True
    assert calculate_emissions(*task_args) == data["id"]
    with pytest.raises(ObjectDoesNotExist):
        calculate_emissions(str(foreign.public_id), *task_args[1:])
    assert Decimal(data["quantity"]) == 6
    assert Decimal(data["intensity"]["value"]) == Decimal("1.5")
    assert data["target"]["status"] == "EXCEEDED"
    assert data["activities"][0]["factor"]["source"] == "Synthetic test source"
    assert client.post(route, period, format="json", **headers).json()["id"] == data["id"]
    assert client.get(route, period, **headers).json()["results"] == [data]
    dashboard = {
        "navigation": [],
        "dashboards": [],
        "analytics_dashboards": [
            {
                "code": "esg",
                "label": "Sustainability",
                "widgets": [
                    {
                        "code": "carbon",
                        "label": "Emissions",
                        "revision": str(revision.public_id),
                        "kind": "emissions",
                        "x": 0,
                        "y": 0,
                        "width": 3,
                        "height": 4,
                    },
                    {
                        "code": "energy",
                        "label": "Consumption",
                        "revision": rollups["consumption"],
                        "kind": "rollup_trend",
                        "x": 3,
                        "y": 0,
                        "width": 3,
                        "height": 4,
                    },
                ],
            }
        ],
    }
    save_workspace(org.public_id, dashboard, actor=admin, publish=True)
    widgets = reverse("analytics-dashboards")
    assert len(client.get(widgets, **headers).json()["dashboards"][0]["widgets"]) == 2
    carbon = reverse("analytics-widget", args=["esg", "carbon"])
    energy = reverse("analytics-widget", args=["esg", "energy"])
    assert client.get(carbon, period, **headers).json()["results"] == [data]
    assert (
        Decimal(
            client.get(energy, {**period, "bucket_hours": 1}, **headers).json()["buckets"][0][
                "quantity"
            ]
        )
        == 12
    )

    report = ReportDefinition.objects.create(
        organization=org,
        code="ESG",
        name="Emissions",
        data_source="business",
        handler_key="esg.emission_result.v1",
        allowed_formats=["CSV"],
    )
    ReportParameter.objects.create(
        definition=report, key="result", data_type="STRING", is_required=True
    )
    run = request_report(
        user=reader,
        organization=org,
        definition_id=report.public_id,
        output_format="CSV",
        parameters={"result": data["id"]},
    )
    assert generate_report(run.pk, str(tenant.public_id)) == str(run.public_id)
    status = report_run_status(reader, org, run.public_id)
    stream, _, _ = open_artifact(reader, org, status["artifact_id"])
    with stream:
        assert b"Synthetic test source" in stream.read()
    utility_report = ReportDefinition.objects.create(
        organization=org,
        code="UTILITY",
        name="Consumption by metering boundary",
        data_source="business",
        handler_key="utility.rollup_period.v1",
        allowed_formats=["CSV"],
    )
    for key in ("revision", "start", "end"):
        ReportParameter.objects.create(
            definition=utility_report, key=key, data_type="STRING", is_required=True
        )
    utility_run = request_report(
        user=reader,
        organization=org,
        definition_id=utility_report.public_id,
        output_format="CSV",
        parameters={"revision": rollups["consumption"], **period},
    )
    assert generate_report(utility_run.pk, str(tenant.public_id)) == str(utility_run.public_id)
    utility_status = report_run_status(reader, org, utility_run.public_id)
    stream, _, _ = open_artifact(reader, org, utility_status["artifact_id"])
    with stream:
        assert b"kwh" in stream.read()
    NumericTelemetry.objects.filter(id=1).update(observed_tenant_id=foreign.public_id)
    missing = client.post(route, period, format="json", **headers).json()
    assert missing["evidence_status"] == "UNAVAILABLE" and missing["quantity"] is None
    assert EmissionInventoryResult.objects.count() == 2
    assert client.get(route, period, **headers).json()["results"] == [missing]
    role.permissions.remove(Permission.objects.get(codename="view_numerictelemetry"))
    assert client.get(route, period, **headers).status_code == 404
    assert client.get(widgets, **headers).json()["dashboards"] == []
    with pytest.raises(PermissionDenied):
        open_artifact(reader, org, status["artifact_id"])
    with pytest.raises(PermissionDenied):
        open_artifact(reader, org, utility_status["artifact_id"])
