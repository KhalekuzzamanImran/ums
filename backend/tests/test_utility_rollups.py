import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import StringIO
from uuid import uuid4

import pytest
from apps.business.models import UtilityRollupRevision
from apps.business.services.utility_rollups import _parse, _summarize
from apps.capabilities.services import configure_tenant, publish_catalog
from apps.catalog.models import Unit, Utility
from apps.devices.models import Device
from apps.licensing.entitlements import LicenseEvaluation
from apps.licensing.verification import VerifiedLicense
from apps.metrics.models import DeviceModelMetric, Metric
from apps.organizations.models import OrganizationMembership, Role, Site
from apps.telemetry.models import NumericTelemetry
from apps.tenancy.models import TenantMembership
from apps.users.models import User
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.urls import reverse
from rest_framework.test import APIClient

from .test_worker_tenant_scope import resources as resources


def test_rollup_rejects_parent_and_submeter_together():
    first = {"boundary": ["service"], "device": str(uuid4()), "metric": str(uuid4())}
    second = {"boundary": ["service", "motor"], "device": str(uuid4()), "metric": str(uuid4())}
    manifest = {
        "code": "site_power",
        "utility": str(uuid4()),
        "operation": "consumption",
        "unit": "kwh",
        "scope": {"kind": "organization", "id": str(uuid4())},
        "meters": [first, second],
    }
    with pytest.raises(ValueError, match="overlapping boundaries"):
        _parse(manifest)
    manifest["meters"] = [{**first, "boundary": ["service", "lighting"]}, second]
    assert len(_parse(manifest)["meters"]) == 2
    manifest["meters"][0]["device"] = second["device"]
    manifest["meters"][0]["metric"] = second["metric"]
    with pytest.raises(ValueError, match="duplicate sources"):
        _parse(manifest)


def test_unavailable_rollup_and_explicit_partial_are_distinct():
    rows = [
        {"quantity": "2000", "factor": "0.001", "site": "one"},
        {"quantity": None, "factor": "1", "site": "two"},
    ]
    assert _summarize(rows, False)["quantity"] is None
    partial = _summarize(rows, True)
    assert partial["quantity"] == "2.000"
    assert partial["completeness"] == "PARTIAL"
    assert all(row["share_percent"] is None for row in partial["sources"])


@pytest.mark.postgres
@pytest.mark.django_db
def test_rollup_revalidates_all_sites_and_observed_ownership(
    resources, settings, monkeypatch, tmp_path
):
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    settings.UTILITY_ANALYTICS_API_ENABLED = True
    (tenant, other), (endpoint, foreign_endpoint) = resources
    first = endpoint.device
    org = first.organization
    second = Device.objects.create(
        organization=org,
        site=Site.objects.create(
            organization=org, concern=first.site.concern, name="Second site", code="SECOND"
        ),
        device_model=first.device_model,
        code="FEED-2",
        name="Feed 2",
    )
    admin = User.objects.create_superuser(email="rollup-admin@example.test")
    reader = User.objects.create_user(email="rollup-reader@example.test")
    TenantMembership.objects.create(tenant=tenant, user=reader, status="ACTIVE")
    action = Role.objects.create(organization=org, code="ROLLUP", name="Rollup reader")
    action.permissions.add(Permission.objects.get(codename="view_numerictelemetry"))
    OrganizationMembership.objects.create(
        user=reader, organization=org, role=action, site=first.site
    )
    feature = "utility.consumption"
    publish_catalog(
        {
            "modules": [{"code": "utility", "label": "Utility"}],
            "features": [{"code": feature, "label": "Consumption", "module": "utility"}],
        },
        actor=admin,
    )
    configure_tenant(tenant.public_id, actor=admin, modules=["utility"], features=[feature])
    license = VerifiedLicense(
        license_id=uuid4(),
        tenant_id=tenant.public_id,
        sequence=1,
        issued_at=0,
        not_before=0,
        expires_at=3600,
        modules=frozenset({"utility"}),
        features=frozenset({feature}),
        device_capacity=2,
        collector_capacity=0,
    )
    monkeypatch.setattr(
        "apps.licensing.entitlements.evaluate_license",
        lambda _: LicenseEvaluation("VALID", license),
    )
    period_start = datetime(2024, 1, 1, tzinfo=UTC)
    period_end = period_start + timedelta(hours=1)
    meters = []
    for pk, device, unit_code, count in ((1, first, "wh", 3000), (2, second, "kwh", 2)):
        meter = DeviceModelMetric.objects.create(
            device_model=device.device_model,
            metric=Metric.objects.create(
                code=f"energy-{pk}",
                name=f"Energy {pk}",
                canonical_unit=Unit.objects.create(
                    code=unit_code, name=unit_code, symbol=unit_code, dimension="energy"
                ),
                semantic="INCREMENTAL",
                value_type="NUMERIC",
            ),
            metadata={"incremental": {"interval_seconds": 3600}},
        )
        NumericTelemetry.objects.create(
            id=pk,
            device=device,
            device_model_metric=meter,
            observed_at=period_end,
            observed_tenant_id=tenant.public_id,
            observed_organization_id=org.public_id,
            observed_site_id=device.site.public_id,
            source_protocol="SNMP",
            value=count,
            event_key=f"rollup-{pk}",
            quality="GOOD",
            ingestion_batch_id=1,
        )
        meters.append(
            {
                "boundary": [f"site-{pk}"],
                "device": str(device.public_id),
                "metric": str(meter.public_id),
            }
        )
    utility = Utility.objects.create(code="ELECTRICITY", name="Electricity")
    manifest = {
        "code": "all_feeds",
        "utility": str(utility.public_id),
        "operation": "consumption",
        "unit": "kwh",
        "scope": {"kind": "organization", "id": str(org.public_id)},
        "meters": meters,
    }
    path = tmp_path / "rollup.json"
    path.write_text(
        json.dumps(
            {
                **manifest,
                "meters": [
                    {**meters[0], "device": str(foreign_endpoint.device.public_id)},
                    meters[1],
                ],
            }
        )
    )
    args = (str(path), "--actor", str(admin.public_id), "--organization", str(org.public_id))
    from django.core.management.base import CommandError

    with pytest.raises(CommandError, match="scoped rollup reference"):
        call_command("configure_utility_rollup", *args, "--publish", stdout=StringIO())
    path.write_text(json.dumps(manifest))
    call_command("configure_utility_rollup", *args, stdout=StringIO())
    assert not UtilityRollupRevision.objects.exists()
    for _ in range(2):
        call_command("configure_utility_rollup", *args, "--publish", stdout=StringIO())
    revision = UtilityRollupRevision.objects.get()
    api = APIClient()
    api.force_authenticate(reader)
    headers = {
        "HTTP_X_TENANT_ID": str(tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(org.public_id),
    }
    route = reverse("utility-rollup", args=[revision.public_id])
    query = {"start": period_start.isoformat(), "end": period_end.isoformat()}
    assert api.get(route, {**query, "allow_partial": "true"}, **headers).status_code == 404
    OrganizationMembership.objects.create(
        user=reader, organization=org, role=action, site=second.site
    )
    response = api.get(route, query, **headers)
    assert response.status_code == 200, response.json()
    assert Decimal(response.json()["quantity"]) == 5
    assert response.json()["completeness"] == "COMPLETE"
    trend_route = reverse("utility-rollup-trend", args=[revision.public_id])
    trend = api.get(trend_route, {**query, "bucket_hours": 1}, **headers)
    assert trend.status_code == 200
    assert Decimal(trend.json()["buckets"][0]["quantity"]) == 5
    assert api.get(trend_route, {**query, "bucket_hours": 2}, **headers).status_code == 400
    assert [Decimal(row["share_percent"]) for row in response.json()["sources"]] == [60, 40]
    assert {item["site"]: Decimal(item["quantity"]) for item in response.json()["sites"]} == {
        str(first.site.public_id): 3,
        str(second.site.public_id): 2,
    }
    assert (
        api.get(route, query, **headers, HTTP_X_SITE_ID=str(first.site.public_id)).status_code
        == 404
    )
    NumericTelemetry.objects.filter(device=second).update(observed_tenant_id=other.public_id)
    assert api.get(route, query, **headers).json()["completeness"] == "UNAVAILABLE"
    partial = api.get(route, {**query, "allow_partial": "true"}, **headers).json()
    assert partial["completeness"] == "PARTIAL"
    assert Decimal(partial["quantity"]) == 3
    assert all(row["share_percent"] is None for row in partial["sources"])
