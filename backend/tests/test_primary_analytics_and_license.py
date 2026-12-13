from datetime import timedelta
from uuid import uuid4

import pytest
from apps.capabilities.services import configure_tenant, publish_catalog
from apps.catalog.models import Unit
from apps.licensing.entitlements import LicenseEvaluation
from apps.licensing.verification import VerifiedLicense
from apps.metrics.models import DeviceModelMetric, Metric
from apps.organizations.models import OrganizationMembership, Role
from apps.telemetry.models import NumericTelemetry
from apps.tenancy.models import MembershipStatus, TenantMembership
from apps.users.models import User
from apps.workspace.services import save_workspace
from apps.workspace.templates import utility_workspace
from django.contrib.auth.models import Permission
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from .test_worker_tenant_scope import resources as resources

pytestmark = [pytest.mark.postgres, pytest.mark.django_db]


def test_primary_license_status_is_platform_only(resources, settings):
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    settings.LICENSE_VENDOR_ENDPOINT = ""
    (tenant, _), _ = resources
    route = reverse("license-status", args=[tenant.public_id])
    client = APIClient()
    settings.LICENSE_STATUS_API_ENABLED = False
    assert client.get(route).status_code == 404
    settings.LICENSE_STATUS_API_ENABLED = True
    assert client.get(route).status_code == 401
    client.force_authenticate(User.objects.create_user(email="ordinary-status@example.test"))
    assert client.get(route).status_code == 403
    client.force_authenticate(User.objects.create_superuser(email="platform-status@example.test"))
    result = client.get(route)
    assert result.status_code == 200
    assert result["Cache-Control"] == "private, no-store"
    assert result.json() == {
        "tenant_id": str(tenant.public_id),
        "license_state": "UNAVAILABLE",
        "vendor_connectivity": "UNCONFIGURED",
    }
    assert client.get(reverse("license-status", args=[uuid4()])).status_code == 404


def test_primary_utility_consumption_enforces_scope_and_quality(resources, settings, monkeypatch):
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    settings.WORKSPACE_API_ENABLED = True
    (tenant, other), (endpoint, foreign) = resources
    device = endpoint.device
    organization = device.organization
    admin = User.objects.create_superuser(email="platform-analytics@example.test")
    reader = User.objects.create_user(email="utility-reader@example.test")
    TenantMembership.objects.create(tenant=tenant, user=reader, status=MembershipStatus.ACTIVE)
    role = Role.objects.create(organization=organization, code="UTILITY", name="Utility reader")
    role.permissions.add(
        Permission.objects.get(
            content_type__app_label="telemetry", codename="view_numerictelemetry"
        )
    )
    grant = OrganizationMembership.objects.create(
        user=reader, organization=organization, role=role, site=device.site
    )
    publish_catalog(
        {
            "modules": [{"code": "utility", "label": "Utility"}],
            "features": [
                {"code": "utility.consumption", "label": "Consumption", "module": "utility"},
                {"code": "utility.peak_demand", "label": "Peak demand", "module": "utility"},
                {
                    "code": "utility.interval_demand",
                    "label": "Interval demand",
                    "module": "utility",
                },
                {"code": "utility.production", "label": "Production", "module": "utility"},
            ],
        },
        actor=admin,
    )
    features = [
        "utility.consumption",
        "utility.peak_demand",
        "utility.interval_demand",
        "utility.production",
    ]
    configure_tenant(tenant.public_id, actor=admin, modules=["utility"], features=features)
    license = VerifiedLicense(
        license_id=uuid4(),
        tenant_id=tenant.public_id,
        sequence=1,
        issued_at=0,
        not_before=0,
        expires_at=3600,
        modules=frozenset({"utility"}),
        features=frozenset(features),
        device_capacity=1,
        collector_capacity=0,
    )
    monkeypatch.setattr(
        "apps.licensing.entitlements.evaluate_license",
        lambda _: LicenseEvaluation("VALID", license),
    )
    metric = DeviceModelMetric.objects.create(
        device_model=device.device_model,
        metric=Metric.objects.create(
            code="water-total",
            name="Water volume",
            semantic="COUNTER",
            value_type="NUMERIC",
            canonical_unit=Unit.objects.create(code="m3", name="Cubic metre", symbol="m³"),
        ),
        metadata={"counter": {"max_gap_seconds": 120, "modulus": "100", "wrap_band": "10"}},
    )
    end = timezone.now().replace(second=0, microsecond=0)
    start = end - timedelta(minutes=1)
    for instant, value, key in ((start, 98, "start"), (end, 3, "end")):
        NumericTelemetry.objects.create(
            observed_at=instant,
            device=device,
            device_model_metric=metric,
            value=value,
            source_protocol="SNMP",
            event_key=key,
            ingestion_batch_id=1,
            observed_tenant_id=tenant.public_id,
            observed_organization_id=organization.public_id,
            observed_site_id=device.site.public_id,
        )
    route = reverse("utility-consumption", args=[device.public_id])
    headers = {
        "HTTP_X_TENANT_ID": str(tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(organization.public_id),
    }
    query = {"metric": str(metric.public_id), "start": start.isoformat(), "end": end.isoformat()}
    client = APIClient()
    settings.UTILITY_ANALYTICS_API_ENABLED = False
    assert client.get(route, query, **headers).status_code == 404
    settings.UTILITY_ANALYTICS_API_ENABLED = True
    assert client.get(route, query, **headers).status_code == 401
    client.force_authenticate(reader)
    result = client.get(route, query, **headers)
    assert result.status_code == 200
    assert result.json()["completeness"] == "COMPLETE"
    assert float(result.json()["quantity"]) == 5
    assert result.json()["unit"] == "m³"
    assert result.json()["rollovers"] == 1
    trend_route = reverse("utility-consumption-trend", args=[device.public_id])
    trend = client.get(
        trend_route,
        {
            **query,
            "start": (end - timedelta(hours=1)).isoformat(),
            "bucket_hours": 1,
        },
        **headers,
    )
    assert trend.status_code == 200
    assert trend.json()["method"] == "cumulative_counter"
    assert trend.json()["buckets"][0]["quantity"] is None
    assert trend.json()["buckets"][0]["completeness"] == "MISSING_BOUNDARY"
    assert client.get(trend_route, {**query, "bucket_hours": 1}, **headers).status_code == 400
    incomplete = client.get(
        route, {**query, "end": (end + timedelta(seconds=1)).isoformat()}, **headers
    )
    assert incomplete.json()["quantity"] is None
    assert incomplete.json()["completeness"] == "MISSING_BOUNDARY"
    assert (
        client.get(
            route, {**query, "start": start.replace(tzinfo=None).isoformat()}, **headers
        ).status_code
        == 400
    )
    assert (
        client.get(
            reverse("utility-consumption", args=[foreign.device.public_id]), query, **headers
        ).status_code
        == 404
    )
    assert (
        client.get(
            route, query, **{**headers, "HTTP_X_TENANT_ID": str(other.public_id)}
        ).status_code
        == 403
    )
    demand_metric = DeviceModelMetric.objects.create(
        device_model=device.device_model,
        metric=Metric.objects.create(
            code="electricity-demand",
            name="Electricity demand",
            semantic="GAUGE",
            value_type="NUMERIC",
            canonical_unit=Unit.objects.create(code="kw", name="Kilowatt", symbol="kW"),
        ),
        metadata={"peak_demand": {"max_gap_seconds": 120}},
    )
    increment_metric = DeviceModelMetric.objects.create(
        device_model=device.device_model,
        metric=Metric.objects.create(
            code="water-interval",
            name="Water interval",
            semantic="INCREMENTAL",
            value_type="NUMERIC",
            canonical_unit=metric.metric.canonical_unit,
        ),
        metadata={"incremental": {"interval_seconds": 30}},
    )
    interval_metric = DeviceModelMetric.objects.create(
        device_model=device.device_model,
        metric=Metric.objects.create(
            code="electricity-interval",
            name="Electricity interval",
            semantic="INCREMENTAL",
            value_type="NUMERIC",
            canonical_unit=Unit.objects.create(
                code="kwh", name="Kilowatt-hour", symbol="kWh", dimension="energy"
            ),
        ),
        metadata={
            "incremental": {"interval_seconds": 30},
            "interval_demand": {"interval_seconds": 30},
        },
    )
    for binding, observed_at, value in (
        (interval_metric, start + timedelta(seconds=30), 0.25),
        (interval_metric, end, 0.5),
        (demand_metric, start, 3),
        (demand_metric, end, 7),
        (increment_metric, start, 100),
        (increment_metric, start + timedelta(seconds=30), 3),
        (increment_metric, end, 4),
    ):
        NumericTelemetry.objects.create(
            observed_at=observed_at,
            device=device,
            device_model_metric=binding,
            value=value,
            source_protocol="SNMP",
            event_key=f"{binding.id}-{observed_at.isoformat()}",
            ingestion_batch_id=1,
            observed_tenant_id=tenant.public_id,
            observed_organization_id=organization.public_id,
            observed_site_id=device.site.public_id,
        )
    period = {"start": start.isoformat(), "end": end.isoformat()}
    demand_route = reverse("utility-peak-demand", args=[device.public_id])
    demand_query = {**period, "metric": str(demand_metric.public_id)}
    peak = client.get(demand_route, demand_query, **headers)
    assert peak.status_code == 200
    assert peak.json()["unit"] == "kW"
    assert float(peak.json()["quantity"]) == 7
    assert client.get(demand_route, query, **headers).status_code == 400
    increment = client.get(route, {**period, "metric": str(increment_metric.public_id)}, **headers)
    assert increment.status_code == 200
    assert float(increment.json()["quantity"]) == 7
    interval_route = reverse("utility-interval-demand", args=[device.public_id])
    interval_query = {**period, "metric": str(interval_metric.public_id)}
    interval = client.get(interval_route, interval_query, **headers)
    assert interval.status_code == 200
    assert interval.json()["unit"] == "kW"
    assert float(interval.json()["quantity"]) == 60
    assert client.get(interval_route, query, **headers).status_code == 400
    production_route = reverse("utility-production", args=[device.public_id])
    assert client.get(production_route, query, **headers).status_code == 400
    metric.metadata["utility_role"] = "production"
    metric.save(update_fields=["metadata"])
    production = client.get(production_route, query, **headers)
    assert production.status_code == 200
    assert float(production.json()["quantity"]) == 5
    assert client.get(route, query, **headers).status_code == 400
    save_workspace(
        organization.public_id,
        utility_workspace(
            {
                "label": "Utility overview",
                "measurements": [
                    {
                        "code": "electricity",
                        "label": "Electricity peak",
                        "kind": "peak_demand",
                        "device": str(device.public_id),
                        "metric": str(demand_metric.public_id),
                    }
                ],
            }
        ),
        actor=admin,
        publish=True,
    )
    widget = "/api/v1/workspace/dashboards/utility/widgets/electricity/"
    assert client.get(widget, **headers).status_code == 400
    assert client.get(widget, period, **headers).json() == peak.json()
    settings.UTILITY_ANALYTICS_API_ENABLED = False
    assert client.get(widget, period, **headers).status_code == 404
    settings.UTILITY_ANALYTICS_API_ENABLED = True
    grant.delete()
    assert client.get(trend_route, {**query, "bucket_hours": 1}, **headers).status_code == 404
    assert client.get(route, query, **headers).status_code == 404
    assert client.get(widget, period, **headers).status_code == 404
    OrganizationMembership.objects.create(
        user=reader, organization=organization, role=role, site=device.site
    )
    configure_tenant(tenant.public_id, actor=admin, modules=["utility"], features=[])
    assert client.get(widget, period, **headers).status_code == 404
    assert client.get(route, query, **headers).status_code == 404
    assert client.get(interval_route, interval_query, **headers).status_code == 404
    assert client.get(production_route, query, **headers).status_code == 404
