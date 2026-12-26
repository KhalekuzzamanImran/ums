from uuid import UUID

from apps.audit.services.writer import AuditWriter
from apps.devices.inventory import IDENTIFIERS, parse_inventory
from apps.devices.models import BacnetController, BacnetPoint, Device, DeviceEndpoint
from apps.metrics.models import DeviceModelMetric
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, Q

CONTROLLER_OPTIONS = {
    "port",
    "network_number",
    "timeout_ms",
    "interval_seconds",
    "retries",
    "bulk_read",
}
CONTROLLER_FIELDS = ("host", "device_instance", *sorted(CONTROLLER_OPTIONS))


def parse_setup(document):
    if not isinstance(document, dict) or document.keys() != {"controller", "points"}:
        raise ValidationError("Expected a controller and point bindings.")
    config = document["controller"]
    if (
        not isinstance(config, dict)
        or {"host", "device_instance"} - config.keys()
        or config.keys() - set(CONTROLLER_FIELDS)
        or not isinstance(config["host"], str)
        or any(
            type(value) is not (bool if key == "bulk_read" else int)
            for key, value in config.items()
            if key != "host"
        )
    ):
        raise ValidationError("Invalid controller settings.")
    controller = BacnetController(**config)
    controller.full_clean(exclude={"endpoint"}, validate_unique=False, validate_constraints=False)

    rows = document["points"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 1000:
        raise ValidationError("Configure between 1 and 1,000 points.")
    inventory, metric_ids = [], []
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {*IDENTIFIERS, "name", "metric"}:
            raise ValidationError("Points require a name, BACnet identifiers and metric UUID.")
        try:
            metric_ids.append(UUID(row["metric"]))
        except (AttributeError, TypeError, ValueError) as exc:
            raise ValidationError("Invalid measurement UUID.") from exc
        inventory.append({key: value for key, value in row.items() if key != "metric"})
    parsed = parse_inventory(inventory)
    if len(set(metric_ids)) != len(metric_ids):
        raise ValidationError("Each measurement may be bound only once.")
    points = []
    for (identifiers, name), metric_id in zip(parsed.items(), metric_ids, strict=True):
        point = BacnetPoint(name=name, **dict(zip(IDENTIFIERS, identifiers, strict=True)))
        point.clean_fields(exclude={"controller"})
        points.append((identifiers, point, metric_id))
    return controller, points


@transaction.atomic
def configure_bacnet(*, actor, tenant_id, device_id, document, apply=False):
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied
    controller, points = parse_setup(document)
    device = (
        Device.objects.select_for_update(of=("self",))
        .filter(
            Q(location__isnull=True) | Q(location__site_id=F("site_id")),
            public_id=device_id,
            is_active=True,
            site__is_active=True,
            site__organization_id=F("organization_id"),
            organization__is_active=True,
            organization__tenant__public_id=tenant_id,
            organization__tenant__status="ACTIVE",
        )
        .select_related("organization", "site", "location")
        .get()
    )
    if device.location and not device.location.is_active:
        raise ValidationError("The device location must be active.")
    bindings = {
        binding.public_id: binding
        for binding in DeviceModelMetric.objects.filter(
            device_model=device.device_model,
            metric__is_active=True,
            is_active=True,
            public_id__in=[metric_id for _, _, metric_id in points],
        ).select_related("metric")
    }
    if len(bindings) != len(points):
        raise ValidationError(
            "An active measurement for this device model is required for each point."
        )

    endpoints = list(device.endpoints.filter(protocol="BACNET_IP")[:2])
    if len(endpoints) > 1 or (
        endpoints
        and (
            not endpoints[0].is_active
            or endpoints[0].address != controller.host
            or endpoints[0].port != controller.port
        )
    ):
        raise ValidationError("Existing BACnet endpoints need a reviewed configuration change.")
    endpoint = (
        endpoints[0]
        if endpoints
        else DeviceEndpoint(
            device=device, protocol="BACNET_IP", address=controller.host, port=controller.port
        )
    )
    existing = None
    if endpoint.pk:
        existing = BacnetController.objects.select_for_update().filter(endpoint=endpoint).first()
    if existing and any(
        getattr(existing, field) != getattr(controller, field) for field in CONTROLLER_FIELDS
    ):
        raise ValidationError(
            "Existing controller settings differ. Use a reviewed configuration change."
        )
    known = (
        {
            tuple(getattr(point, field) for field in IDENTIFIERS): point
            for point in existing.points.all()
        }
        if existing
        else {}
    )
    additions = []
    for identifiers, point, metric_id in points:
        binding = bindings[metric_id]
        old = known.get(identifiers)
        if old and (
            not old.is_active
            or old.name != point.name
            or old.metric_id != binding.pk
            or old.location_id != device.location_id
        ):
            raise ValidationError("An existing point differs. Use a reviewed binding change.")
        if not old:
            point.metric = binding
            point.location = device.location
            additions.append(point)
    desired_metrics = {point.metric_id for point in additions}
    if any(point.is_active and point.metric_id in desired_metrics for point in known.values()):
        raise ValidationError("A measurement is already bound to another active point.")

    result = {
        "device": str(device.public_id),
        "controller": str(existing.public_id) if existing else None,
        "new_points": len(additions),
        "applied": apply,
    }
    if not apply:
        return result
    if endpoint.pk is None:
        endpoint.full_clean()
        endpoint.save()
    if existing is None:
        controller.endpoint = endpoint
        controller.full_clean()
        controller.save()
    else:
        controller = existing
    for point in additions:
        point.controller = controller
        point.clean()
    BacnetPoint.objects.bulk_create(additions)
    if existing is None or additions:
        AuditWriter.write(
            category="BACNET",
            action="CONFIGURE",
            actor_user=actor,
            organization=device.organization,
            object_type="BacnetController",
            object_id=str(controller.public_id),
            metadata={"new_points": len(additions)},
        )
    return {**result, "controller": str(controller.public_id)}
