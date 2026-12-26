from apps.audit.services.writer import AuditWriter
from apps.devices.models import BacnetController, BacnetPoint
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

IDENTIFIERS = ("object_type", "object_instance", "property_identifier")


def parse_inventory(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 10000:
        raise ValidationError("Inventory must contain 1 to 10,000 points.")
    result = {}
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {*IDENTIFIERS, "name"}:
            raise ValidationError(
                "Inventory rows require object type, instance, property and name."
            )
        key = tuple(row[field] for field in IDENTIFIERS)
        if any(type(value) is not int for value in key):
            raise ValidationError("BACnet identifiers must be integers.")
        if key in result:
            raise ValidationError("Duplicate BACnet point.")
        if not isinstance(row["name"], str) or not row["name"].strip():
            raise ValidationError("A point name is required.")
        result[key] = row["name"].strip()
    return result


@transaction.atomic
def import_inventory(*, actor, tenant_id, controller_id, rows):
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied
    inventory = parse_inventory(rows)
    controller = BacnetController.objects.select_for_update(of=("self",)).get(
        public_id=controller_id,
        endpoint__device__organization__tenant__public_id=tenant_id,
        endpoint__device__organization__tenant__status="ACTIVE",
    )
    controller.full_clean()
    existing = set(controller.points.values_list(*IDENTIFIERS))
    additions = []
    for identifiers, name in inventory.items():
        point = BacnetPoint(
            controller=controller, name=name, **dict(zip(IDENTIFIERS, identifiers, strict=True))
        )
        point.clean_fields()
        if identifiers not in existing:
            additions.append(point)
    BacnetPoint.objects.bulk_create(additions)
    AuditWriter.write(
        category="BACNET",
        action="IMPORT_INVENTORY",
        actor_user=actor,
        organization=controller.endpoint.device.organization,
        object_type="BacnetController",
        object_id=str(controller_id),
        metadata={"created": len(additions), "tenant_id": str(tenant_id)},
    )
    return len(additions)
