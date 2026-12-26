import re

from apps.metrics.models import MetricSemantic
from django.core.exceptions import ValidationError

ROLE_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")


def validate_measurement_roles(roles):
    if not isinstance(roles, dict) or len(roles) > 40:
        raise ValidationError("Provide at most 40 equipment measurement roles.")
    for code, rule in roles.items():
        if (
            not isinstance(code, str)
            or not ROLE_CODE.fullmatch(code)
            or not isinstance(rule, dict)
            or set(rule) != {"required", "semantic", "unit"}
            or type(rule["required"]) is not bool
            or rule["semantic"] not in MetricSemantic.values
        ):
            raise ValidationError(
                "Each equipment role needs a valid code, required flag and semantic."
            )
        unit = rule["unit"]
        if rule["semantic"] == MetricSemantic.STATE:
            if unit is not None:
                raise ValidationError("State roles require a null unit.")
        elif not isinstance(unit, str) or not unit.strip() or len(unit) > 30:
            raise ValidationError("Numeric roles require an engineering unit code.")


def validate_measurement_role(rule, metric):
    unit = metric.canonical_unit
    code = unit.code if unit and unit.is_active else None
    if (
        not metric.is_active
        or metric.semantic != rule["semantic"]
        or metric.value_type != ("STATE" if rule["semantic"] == MetricSemantic.STATE else "NUMERIC")
        or code != rule["unit"]
        or (rule["semantic"] == MetricSemantic.STATE and unit is not None)
    ):
        raise ValidationError("Measurement semantic, type or active unit does not match its role.")
