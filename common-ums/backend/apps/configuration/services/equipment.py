from uuid import UUID

from apps.audit.services.writer import AuditWriter
from apps.catalog.models import Utility
from apps.configuration.measurement_roles import ROLE_CODE
from apps.configuration.models import (
    DeviceCollectionAssignment,
    EquipmentAsset,
    EquipmentMeasurementBinding,
    EquipmentTemplate,
    UtilitySystem,
)
from apps.devices.models import Device
from apps.metrics.models import DeviceModelMetric
from apps.organizations.models import Location, Site
from apps.tenancy.models import Tenant
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, Q

EQUIPMENT_FEATURE = "utility.equipment"


def parse_equipment_setup(document):
    required = {"device", "template", "system"}
    if not isinstance(document, dict) or not required <= document.keys() <= required | {
        "measurements"
    }:
        raise ValidationError("Expected device, template and system configuration.")
    system = document["system"]
    if (
        not isinstance(system, dict)
        or system.keys() != {"code", "name", "utility", "location"}
        or not isinstance(system["code"], str)
        or not 1 <= len(system["code"].strip()) <= 80
        or not isinstance(system["name"], str)
        or not 1 <= len(system["name"].strip()) <= 180
    ):
        raise ValidationError("Invalid system configuration.")
    measurements = document.get("measurements", {})
    if not isinstance(measurements, dict) or len(measurements) > 40:
        raise ValidationError("Provide at most 40 equipment bindings.")
    try:
        roles = {}
        for code, item in measurements.items():
            if (
                not isinstance(code, str)
                or not ROLE_CODE.fullmatch(code)
                or not isinstance(item, dict)
                or item.keys() != {"device", "metric"}
            ):
                raise ValidationError("Each role binding needs a device and metric UUID.")
            roles[code] = (UUID(item["device"]), UUID(item["metric"]))
        return {
            "measurements": roles,
            "device_id": UUID(document["device"]),
            "template_id": UUID(document["template"]),
            "utility_id": UUID(system["utility"]),
            "location_id": UUID(system["location"]) if system["location"] is not None else None,
            "code": system["code"].strip().upper(),
            "name": system["name"].strip(),
        }
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValidationError("Equipment references must use public UUIDs.") from exc


def _plan_measurements(asset, tenant, selections):
    current = (
        {
            binding.role: binding
            for binding in asset.role_bindings.select_related(
                "measurement__metric__canonical_unit", "device__location"
            )
        }
        if asset.pk
        else {}
    )
    additions = []
    for role, (device_id, metric_id) in selections.items():
        if role in current:
            binding = current[role]
            if (binding.device.public_id, binding.measurement.public_id) != (device_id, metric_id):
                raise ValidationError("Existing equipment measurement binding differs.")
            continue
        device = (
            Device.objects.select_for_update(of=("self",))
            .select_related("location")
            .get(
                public_id=device_id,
                site=asset.system.site,
                organization__tenant=tenant,
                is_active=True,
                organization__is_active=True,
            )
        )
        measurement = DeviceModelMetric.objects.select_related("metric__canonical_unit").get(
            public_id=metric_id,
            device_model=device.device_model,
            is_active=True,
        )
        binding = EquipmentMeasurementBinding(role=role, device=device, measurement=measurement)
        current[role] = binding
        additions.append(binding)
    missing = sorted(
        code
        for code, rule in asset.template.measurement_roles.items()
        if rule["required"] and code not in current
    )
    if missing:
        raise ValidationError(f"Missing required measurement roles: {', '.join(missing)}.")
    for binding in current.values():
        binding.validate_for(asset)
    return additions


@transaction.atomic
def configure_equipment(*, actor, tenant_id, document, apply=False):
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied
    setup = parse_equipment_setup(document)
    tenant = Tenant.objects.select_for_update().get(public_id=tenant_id, status="ACTIVE")
    device = (
        Device.objects.select_for_update(of=("self",))
        .filter(
            Q(location__isnull=True) | Q(location__site_id=F("site_id"), location__is_active=True),
            public_id=setup["device_id"],
            is_active=True,
            site__is_active=True,
            site__organization_id=F("organization_id"),
            organization__is_active=True,
            organization__tenant=tenant,
        )
        .select_related("organization")
        .get()
    )
    site = Site.objects.select_for_update().get(pk=device.site_id)
    template = EquipmentTemplate.objects.select_related("device_model", "profile").get(
        public_id=setup["template_id"],
        is_active=True,
        device_model=device.device_model,
        device_model__is_active=True,
    )
    template.clean()
    utility = Utility.objects.get(public_id=setup["utility_id"], is_active=True)
    location = None
    if setup["location_id"] is not None:
        location = Location.objects.get(public_id=setup["location_id"], site=site, is_active=True)
        if device.location_id != location.pk:
            raise ValidationError("The system location must match the attached device location.")

    system = UtilitySystem.objects.filter(site=site, code=setup["code"]).first()
    if system and (
        system.utility_id != utility.pk
        or system.location_id != (location.pk if location else None)
        or system.name != setup["name"]
        or not system.is_active
    ):
        raise ValidationError("Existing utility system differs from the manifest.")
    if not system:
        system = UtilitySystem(
            site=site, location=location, utility=utility, code=setup["code"], name=setup["name"]
        )
        system.full_clean()
    existing = EquipmentAsset.objects.filter(device=device).first()
    if existing and (
        existing.system_id != system.pk
        or existing.template_id != template.pk
        or not existing.is_active
    ):
        raise ValidationError("Existing equipment assignment differs from the manifest.")
    asset = existing or EquipmentAsset(system=system, template=template, device=device)
    asset.clean()
    additions = _plan_measurements(asset, tenant, setup["measurements"])

    profile = template.profile
    assignment = DeviceCollectionAssignment.objects.filter(device=device).first()
    if profile and (
        not profile.is_active
        or (assignment and assignment.profile_id != profile.pk)
        or profile.profile_metrics.filter(is_enabled=True)
        .exclude(
            device_model_metric__device_model=device.device_model,
            device_model_metric__is_active=True,
            device_model_metric__metric__is_active=True,
        )
        .exists()
    ):
        raise ValidationError(
            "The template collection profile or current assignment is incompatible."
        )
    result = {
        "device": str(device.public_id),
        "asset": str(asset.public_id) if asset.pk else None,
        "system": str(system.public_id) if system.pk else None,
        "applied": apply,
        **(
            {"new_roles": [binding.role for binding in additions]}
            if template.measurement_roles
            else {}
        ),
    }
    if not apply:
        return result
    if system.pk is None:
        system.save()
        asset.system = system
    if asset.pk is None:
        asset.full_clean()
        asset.save()
    for binding in additions:
        binding.asset = asset
        binding.save()
    if profile and assignment is None:
        DeviceCollectionAssignment.objects.create(device=device, profile=profile, is_active=False)
    if existing is None or additions:
        AuditWriter.write(
            category="EQUIPMENT",
            action="CONFIGURE",
            actor_user=actor,
            organization=device.organization,
            object_type="EquipmentAsset",
            object_id=str(asset.public_id),
            metadata={
                "system": str(system.public_id),
                "measurement_roles": [binding.role for binding in additions],
            },
        )
    return {**result, "asset": str(asset.public_id), "system": str(system.public_id)}
