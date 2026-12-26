from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from apps.capabilities.services import configure_tenant, publish_catalog
from apps.catalog.models import Unit, Utility
from apps.configuration.models import (
    EquipmentAsset,
    EquipmentMeasurementBinding,
    EquipmentTemplate,
    UtilitySystem,
)
from apps.devices.models import BacnetController, BacnetPoint, Device, DeviceEndpoint
from apps.edge.models import EdgeAssignment, EdgeCollector, EdgeRevision
from apps.licensing.entitlements import LicenseEvaluation
from apps.licensing.verification import VerifiedLicense
from apps.metrics.models import DeviceModelMetric, Metric
from apps.organizations.models import Location, OrganizationMembership, Role
from apps.telemetry.models import LatestNumericTelemetry
from apps.tenancy.models import TenantMembership
from apps.users.models import User
from django.contrib.auth.models import Permission
from django.urls import reverse
from rest_framework.test import APIClient

from .test_worker_tenant_scope import resources as resources


@pytest.mark.postgres
@pytest.mark.django_db
def test_readiness_checks_all_sources_and_distinguishes_acknowledged_collection(
    resources, settings, monkeypatch
):
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    settings.EQUIPMENT_API_ENABLED = True
    settings.BMS_TELEMETRY_API_ENABLED = True
    (tenant, foreign), (endpoint, _) = resources
    primary, org = endpoint.device, endpoint.device.organization
    admin = User.objects.create_superuser(email="readiness-admin@example.test")
    reader = User.objects.create_user(email="readiness-reader@example.test")
    scope = Location.objects.create(site=primary.site, code="A", name="Equipment floor")
    peer_scope = Location.objects.create(site=primary.site, code="B", name="Meter room")
    primary.location = scope
    primary.save()
    peer = Device.objects.create(
        organization=org,
        site=primary.site,
        location=peer_scope,
        device_model=primary.device_model,
        name="Production meter",
        code="METER",
    )
    TenantMembership.objects.create(tenant=tenant, user=reader, status="ACTIVE")
    reviewer = Role.objects.create(organization=org, code="CHECK", name="Check inventory")
    reviewer.permissions.add(
        Permission.objects.get(codename="view_equipmentasset"),
        Permission.objects.get(codename="view_latestnumerictelemetry"),
    )
    OrganizationMembership.objects.create(
        user=reader, organization=org, location=scope, role=reviewer
    )
    features = {"utility.equipment", "bms.telemetry"}
    publish_catalog(
        {
            "modules": [{"code": "utility", "label": "Utility"}, {"code": "bms", "label": "BMS"}],
            "features": [
                {"code": code, "label": code, "module": code.split(".")[0]}
                for code in sorted(features)
            ],
        },
        actor=admin,
    )
    configure_tenant(
        tenant.public_id, actor=admin, modules=["utility", "bms"], features=sorted(features)
    )
    active = VerifiedLicense(
        license_id=uuid4(),
        tenant_id=tenant.public_id,
        sequence=1,
        issued_at=0,
        not_before=0,
        expires_at=3600,
        modules=frozenset({"utility", "bms"}),
        features=frozenset(features),
        device_capacity=3,
        collector_capacity=1,
    )
    monkeypatch.setattr(
        "apps.licensing.entitlements.evaluate_license", lambda _: LicenseEvaluation("VALID", active)
    )
    metric = DeviceModelMetric.objects.create(
        device_model=peer.device_model,
        metric=Metric.objects.create(
            code="temperature",
            name="Temperature",
            semantic="GAUGE",
            value_type="NUMERIC",
            canonical_unit=Unit.objects.create(code="c", name="Celsius", symbol="C"),
        ),
    )
    template = EquipmentTemplate.objects.create(
        code="OVEN",
        kind="BOX_OVEN",
        name="Oven",
        device_model=primary.device_model,
        measurement_roles={"temperature": {"required": True, "semantic": "GAUGE", "unit": "c"}},
    )
    system = UtilitySystem.objects.create(
        site=primary.site,
        utility=Utility.objects.create(code="GAS", name="Natural gas"),
        code="HEAT",
        name="Heating",
    )
    asset = EquipmentAsset.objects.create(system=system, template=template, device=primary)
    EquipmentMeasurementBinding.objects.create(
        asset=asset, device=peer, measurement=metric, role="temperature"
    )
    api = APIClient()
    api.force_authenticate(reader)
    headers = {
        "HTTP_X_TENANT_ID": str(tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(org.public_id),
    }
    readiness = reverse("equipment-readiness", args=[asset.public_id])
    freshness = reverse("measurement-freshness", args=[peer.public_id, metric.public_id])
    assert api.get(readiness, **headers).status_code == 404
    assert api.get(freshness, {"max_age_seconds": 60}, **headers).status_code == 404
    OrganizationMembership.objects.create(
        user=reader, organization=org, location=peer_scope, role=reviewer
    )
    assert api.get(readiness, **headers).json()["roles"][0]["state"] == "COLLECTION_UNCONFIGURED"

    controller = BacnetController.objects.create(
        endpoint=DeviceEndpoint.objects.create(
            device=peer, protocol="BACNET_IP", address="192.0.2.1", port=47808
        ),
        host="192.0.2.1",
        device_instance=13,
    )
    BacnetPoint.objects.create(
        controller=controller,
        metric=metric,
        object_type=0,
        object_instance=14,
        property_identifier=85,
    )
    collector = EdgeCollector.objects.create(site=peer.site, token_digest=uuid4().hex, name="Edge")
    assignment = EdgeAssignment.objects.create(collector=collector, controller=controller)
    assert api.get(readiness, **headers).json()["roles"][0]["state"] == "EDGE_UNACKNOWLEDGED"

    now = datetime(2025, 9, 1, 10, tzinfo=UTC)
    EdgeRevision.objects.create(
        collector=collector,
        number=1,
        acknowledged_at=now,
        payload={
            "assignment_id": str(assignment.public_id),
            "ownership": {
                "tenant": str(tenant.public_id),
                "organization": str(org.public_id),
                "site": str(peer.site.public_id),
                "device": str(peer.public_id),
                "location": str(peer_scope.public_id),
            },
            "points": [{"metric_id": metric.pk}],
        },
    )
    assert api.get(readiness, **headers).json() == {
        "asset": str(asset.public_id),
        "configured": True,
        "roles": [{"role": "temperature", "required": True, "state": "EDGE_ACKNOWLEDGED"}],
    }
    monkeypatch.setattr("apps.telemetry.services.freshness.timezone.now", lambda: now)
    query = {"max_age_seconds": 60}
    assert api.get(freshness, query, **headers).json()["status"] == "MISSING"
    latest = LatestNumericTelemetry.objects.create(
        device=peer,
        device_model_metric=metric,
        observed_at=now - timedelta(seconds=61),
        observed_tenant_id=tenant.public_id,
        observed_organization_id=org.public_id,
        observed_site_id=peer.site.public_id,
        observed_location_id=peer_scope.public_id,
        value=19.5,
        quality="GOOD",
        source_protocol="BACNET_IP",
    )
    assert api.get(freshness, query, **headers).json()["status"] == "STALE"
    assert api.get(freshness, {"max_age_seconds": 61}, **headers).json()["status"] == "FRESH"
    LatestNumericTelemetry.objects.filter(pk=latest.pk).update(quality="COMMUNICATION_ERROR")
    assert api.get(freshness, query, **headers).json()["status"] == "INVALID_QUALITY"
    LatestNumericTelemetry.objects.filter(pk=latest.pk).update(observed_tenant_id=foreign.public_id)
    assert api.get(freshness, query, **headers).json()["status"] == "MISSING"
