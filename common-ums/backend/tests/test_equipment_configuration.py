import json
from io import StringIO
from uuid import uuid4

import pytest
from apps.capabilities.services import configure_tenant, publish_catalog
from apps.catalog.models import Unit, Utility
from apps.configuration.models import (
    CollectionProfile,
    DeviceCollectionAssignment,
    EquipmentAsset,
    EquipmentTemplate,
    UtilitySystem,
)
from apps.configuration.services.equipment import EQUIPMENT_FEATURE, parse_equipment_setup
from apps.devices.bacnet_setup import parse_setup
from apps.devices.models import BacnetController, Device
from apps.licensing.entitlements import LicenseEvaluation
from apps.licensing.verification import VerifiedLicense
from apps.metrics.models import DeviceModelMetric, Metric
from apps.organizations.models import Location, OrganizationMembership, Role
from apps.tenancy.models import MembershipStatus, TenantMembership
from apps.users.models import User
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse
from rest_framework.test import APIClient

from .test_worker_tenant_scope import resources as resources


def test_manifests_validate_bacnet_points_and_equipment_references():
    point = {
        "object_type": 0,
        "object_instance": 1,
        "property_identifier": 85,
        "name": "Flow",
        "metric": str(uuid4()),
    }
    settings = {"host": "192.0.2.2", "device_instance": 2}
    controller, points = parse_setup({"controller": settings, "points": [point]})
    assert controller.port == 47808
    assert points[0][0] == (0, 1, 85)
    with pytest.raises(ValidationError, match="Duplicate"):
        parse_setup({"controller": settings, "points": [point, point]})
    with pytest.raises(ValidationError, match="measurement may be bound"):
        parse_setup({"controller": settings, "points": [point, {**point, "object_instance": 2}]})

    document = {
        "device": str(uuid4()),
        "template": str(uuid4()),
        "system": {
            "code": " steam ",
            "name": "Steam supply",
            "utility": str(uuid4()),
            "location": None,
        },
    }
    assert parse_equipment_setup(document)["code"] == "STEAM"
    document["system"]["location"] = "foreign-site"
    with pytest.raises(ValidationError, match="public UUIDs"):
        parse_equipment_setup(document)


@pytest.mark.postgres
@pytest.mark.django_db
def test_equipment_preview_apply_and_detail_enforce_scope(
    resources, settings, tmp_path, monkeypatch
):
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    (tenant, other), (endpoint, foreign) = resources
    device = endpoint.device
    org = device.organization
    admin = User.objects.create_superuser(email="equipment-admin@example.test")
    reader = User.objects.create_user(email="equipment-viewer@example.test")
    location = Location.objects.create(site=device.site, code="STEAM", name="Steam room")
    wrong_location = Location.objects.create(site=foreign.device.site, code="STEAM", name="Steam")
    device.location = location
    device.save()
    utility = Utility.objects.create(code="STEAM", name="Steam")
    profile = CollectionProfile.objects.create(code="SHARED", name="Shared Steam")
    template = EquipmentTemplate.objects.create(
        code="STEAM-MONITOR",
        name="Steam monitor",
        kind="STEAM_BOILER",
        device_model=device.device_model,
        profile=profile,
    )
    manifest = {
        "device": str(device.public_id),
        "template": str(template.public_id),
        "system": {
            "code": "steam",
            "name": "Steam supply",
            "utility": str(utility.public_id),
            "location": str(location.public_id),
        },
    }
    document = tmp_path / "asset.json"
    args = (str(document), "--actor", str(admin.public_id), "--tenant", str(tenant.public_id))
    document.write_text(json.dumps(manifest), encoding="utf-8")
    preview = StringIO()
    call_command("configure_equipment", *args, stdout=preview)
    assert json.loads(preview.getvalue())["applied"] is False
    assert not UtilitySystem.objects.exists()
    manifest["system"]["location"] = str(wrong_location.public_id)
    document.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(CommandError):
        call_command("configure_equipment", *args, "--apply")
    assert not UtilitySystem.objects.exists()
    manifest["system"]["location"] = str(location.public_id)
    document.write_text(json.dumps(manifest), encoding="utf-8")
    for _ in range(2):
        call_command("configure_equipment", *args, "--apply", stdout=StringIO())
    assert UtilitySystem.objects.count() == 1
    asset = EquipmentAsset.objects.get()
    assert asset.system.location == location
    assert not DeviceCollectionAssignment.objects.get(device=device).is_active

    unit = Unit.objects.create(code="kg", name="Kilogram", symbol="kg")
    binding = DeviceModelMetric.objects.create(
        device_model=device.device_model,
        metric=Metric.objects.create(
            code="mass",
            name="Mass",
            semantic="COUNTER",
            value_type="NUMERIC",
            canonical_unit=unit,
        ),
    )
    controller_manifest = tmp_path / "bacnet.json"
    controller_manifest.write_text(
        json.dumps(
            {
                "controller": {"host": "192.0.2.2", "device_instance": 2},
                "points": [
                    {
                        "object_type": 0,
                        "object_instance": 1,
                        "property_identifier": 85,
                        "name": "Mass",
                        "metric": str(binding.public_id),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    controller_args = (
        str(controller_manifest),
        "--actor",
        str(admin.public_id),
        "--device",
        str(device.public_id),
    )
    with pytest.raises(CommandError):
        call_command(
            "configure_bacnet", *controller_args, "--tenant", str(other.public_id), "--apply"
        )
    assert not BacnetController.objects.exists()
    for _ in range(2):
        call_command(
            "configure_bacnet",
            *controller_args,
            "--tenant",
            str(tenant.public_id),
            "--apply",
            stdout=StringIO(),
        )
    controller = BacnetController.objects.get()
    point = controller.points.get()
    assert point.metric_id == binding.pk

    publish_catalog(
        {
            "modules": [{"code": "utility", "label": "Utility"}],
            "features": [{"code": EQUIPMENT_FEATURE, "label": "Equipment", "module": "utility"}],
        },
        actor=admin,
    )
    configure_tenant(
        tenant.public_id, actor=admin, modules=["utility"], features=[EQUIPMENT_FEATURE]
    )
    license = VerifiedLicense(
        license_id=uuid4(),
        tenant_id=tenant.public_id,
        sequence=1,
        issued_at=0,
        not_before=0,
        expires_at=3600,
        modules=frozenset({"utility"}),
        features=frozenset({EQUIPMENT_FEATURE}),
        device_capacity=1,
        collector_capacity=0,
    )
    monkeypatch.setattr(
        "apps.licensing.entitlements.evaluate_license",
        lambda _: LicenseEvaluation("VALID", license),
    )
    TenantMembership.objects.create(tenant=tenant, user=reader, status=MembershipStatus.ACTIVE)
    role = Role.objects.create(organization=org, code="EQUIPMENT", name="Equipment reader")
    role.permissions.add(
        Permission.objects.get(
            content_type__app_label="configuration", codename="view_equipmentasset"
        )
    )
    grant = OrganizationMembership.objects.create(
        user=reader, organization=org, location=location, role=role
    )
    route = reverse("equipment-detail", args=[asset.public_id])
    headers = {
        "HTTP_X_TENANT_ID": str(tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(org.public_id),
        "HTTP_X_SITE_ID": str(device.site.public_id),
        "HTTP_X_LOCATION_ID": str(location.public_id),
    }
    client = APIClient()
    settings.EQUIPMENT_API_ENABLED = False
    assert client.get(route, **headers).status_code == 404
    settings.EQUIPMENT_API_ENABLED = True
    assert client.get(route, **headers).status_code == 401
    client.force_authenticate(reader)
    result = client.get(route, **headers)
    assert result.status_code == 200
    assert result.json()["utility"] == "STEAM"
    assert result.json()["endpoints"] == [
        {"id": str(endpoint.public_id), "protocol": "SNMP"},
        {"id": str(controller.endpoint.public_id), "protocol": "BACNET_IP"},
    ]
    assert result.json()["measurements"] == [
        {"id": str(binding.public_id), "code": "mass", "semantic": "COUNTER", "unit": "kg"}
    ]
    assert result.json()["bacnet_points"] == [
        {
            "id": str(point.public_id),
            "endpoint": str(controller.endpoint.public_id),
            "measurement": str(binding.public_id),
            "name": "Mass",
        }
    ]
    assert result.json()["collection_profile"] == str(profile.public_id)
    assert not result.json()["collection_active"]
    assert (
        client.get(route, **{**headers, "HTTP_X_TENANT_ID": str(other.public_id)}).status_code
        == 403
    )
    meter_room = Location.objects.create(site=device.site, code="METER", name="Meter room")
    secondary = Device.objects.create(
        organization=org,
        site=device.site,
        location=meter_room,
        code="METER-2",
        name="Meter 2",
        device_model=device.device_model,
    )
    primary = Device.objects.create(
        organization=org,
        site=device.site,
        location=location,
        code="GEN-1",
        name="Generator",
        device_model=device.device_model,
    )
    roles_template = EquipmentTemplate.objects.create(
        code="METER-ROLES",
        name="Meter roles",
        kind="GAS_GENERATOR",
        device_model=device.device_model,
        measurement_roles={
            "mass": {"required": True, "semantic": "COUNTER", "unit": "kg"},
            "pressure": {"required": False, "semantic": "GAUGE", "unit": "bar"},
        },
    )
    role_manifest = {
        "device": str(primary.public_id),
        "template": str(roles_template.public_id),
        "system": {**manifest["system"], "code": "METERS", "location": None},
    }
    document.write_text(json.dumps(role_manifest), encoding="utf-8")
    with pytest.raises(CommandError, match="Missing required"):
        call_command("configure_equipment", *args, "--apply")
    assert not UtilitySystem.objects.filter(code="METERS").exists()
    role_manifest["measurements"] = {
        "mass": {"device": str(secondary.public_id), "metric": str(binding.public_id)},
        "pressure": {"device": str(secondary.public_id), "metric": str(binding.public_id)},
    }
    document.write_text(json.dumps(role_manifest), encoding="utf-8")
    with pytest.raises(CommandError, match="does not match its role"):
        call_command("configure_equipment", *args, "--apply")
    del role_manifest["measurements"]["pressure"]
    document.write_text(json.dumps(role_manifest), encoding="utf-8")
    for _ in range(2):
        call_command("configure_equipment", *args, "--apply", stdout=StringIO())
    role_asset = EquipmentAsset.objects.get(device=primary)
    roles_route = reverse("equipment-roles", args=[role_asset.public_id])
    assert client.get(roles_route, **headers).json() == []
    org_headers = {key: value for key, value in headers.items() if key != "HTTP_X_LOCATION_ID"}
    assert client.get(roles_route, **org_headers).json() == []
    OrganizationMembership.objects.create(
        user=reader, organization=org, location=meter_room, role=role
    )
    assert client.get(roles_route, **org_headers).json() == [
        {
            "role": "mass",
            "device": str(secondary.public_id),
            "measurement": str(binding.public_id),
            "unit": "kg",
        }
    ]
    grant.delete()
    assert client.get(route, **headers).status_code == 404
