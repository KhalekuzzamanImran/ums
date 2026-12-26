import re
from uuid import UUID

from apps.audit.services.writer import AuditWriter
from apps.catalog.models import DeviceModel, Unit, Utility
from apps.configuration.measurement_roles import validate_measurement_roles
from apps.configuration.models import CollectionProfile, EquipmentTemplate
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

UTILITIES = {
    "ELECTRICITY": "Electricity",
    "WATER": "Water",
    "NATURAL_GAS": "Natural gas",
    "DIESEL": "Diesel",
    "STEAM": "Steam",
    "COMPRESSED_AIR": "Compressed air",
    "THERMAL_ENERGY": "Thermal energy",
}


def _validate_catalog(document):
    if not isinstance(document, dict) or document.keys() != {"utilities", "templates"}:
        raise ValidationError("Provide utilities and templates.")
    utilities, templates = document["utilities"], document["templates"]
    if (
        not isinstance(utilities, list)
        or any(not isinstance(code, str) or code not in UTILITIES for code in utilities)
        or len(set(utilities)) != len(utilities)
        or not isinstance(templates, list)
        or len(templates) > 100
        or not (utilities or templates)
    ):
        raise ValidationError("Use supported utilities and at most 100 templates.")
    codes = set()
    for row in templates:
        if (
            not isinstance(row, dict)
            or row.keys() != {"code", "name", "kind", "device_model", "profile", "roles"}
            or not isinstance(row["code"], str)
            or not re.fullmatch(r"[A-Z][A-Z0-9_-]{0,79}", row["code"])
            or row["code"] in codes
            or not isinstance(row["name"], str)
            or not 1 <= len(row["name"].strip()) <= 180
            or not isinstance(row["kind"], str)
            or not isinstance(row["device_model"], str)
            or (row["profile"] is not None and not isinstance(row["profile"], str))
        ):
            raise ValidationError("Use unique equipment template codes and complete settings.")
        codes.add(row["code"])
        validate_measurement_roles(row["roles"])
    return utilities, templates


def _template_defaults(row):
    codes = {item["unit"] for item in row["roles"].values() if item["unit"] is not None}
    if codes != set(
        Unit.objects.filter(code__in=codes, is_active=True).values_list("code", flat=True)
    ):
        raise ValidationError("Every numeric role must reference an active engineering unit.")
    model = DeviceModel.objects.get(public_id=UUID(row["device_model"]), is_active=True)
    profile = (
        CollectionProfile.objects.get(
            public_id=UUID(row["profile"]), organization__isnull=True, is_active=True
        )
        if row["profile"] is not None
        else None
    )
    defaults = {
        "name": row["name"].strip(),
        "kind": row["kind"],
        "device_model": model,
        "profile": profile,
        "measurement_roles": row["roles"],
    }
    EquipmentTemplate(code=row["code"], **defaults).full_clean(validate_unique=False)
    return defaults


@transaction.atomic
def configure_equipment_catalog(document, *, actor, publish=False):
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied
    utilities, templates = _validate_catalog(document)
    result = {"utilities": {}, "templates": {}, "published": publish}
    for code in sorted(utilities):
        utility = Utility.objects.filter(code=code).first()
        if utility and not utility.is_active:
            raise ValidationError("A selected utility is inactive. Review the catalog entry.")
        if utility is None and publish:
            utility, created = Utility.objects.get_or_create(
                code=code, defaults={"name": UTILITIES[code]}
            )
            if created:
                _audit(actor, utility)
        result["utilities"][code] = str(utility.public_id) if utility else None
    for row in sorted(templates, key=lambda entry: entry["code"]):
        code = row["code"]
        defaults = _template_defaults(row)
        template = EquipmentTemplate.objects.filter(code=code).first()
        if template is None and publish:
            template, created = EquipmentTemplate.objects.get_or_create(
                code=code, defaults=defaults
            )
            if created:
                _audit(actor, template)
        if template and (
            not template.is_active
            or any(getattr(template, name) != value for name, value in defaults.items())
        ):
            raise ValidationError(
                "An existing template differs. Publish under a new template code."
            )
        result["templates"][code] = str(template.public_id) if template else None
    return result


def _audit(actor, item):
    AuditWriter.write(
        category="CONFIGURATION",
        action="PUBLISH",
        actor_user=actor,
        object_type=type(item).__name__,
        object_id=str(item.public_id),
    )
