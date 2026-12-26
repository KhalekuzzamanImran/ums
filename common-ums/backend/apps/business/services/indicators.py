import re
from datetime import timedelta
from decimal import Decimal, DecimalException, localcontext
from uuid import UUID

from apps.audit.services.writer import AuditWriter
from apps.business.models import (
    CalculationQuality,
    CalculationRun,
    DerivedMetric,
    DerivedMetricFormula,
    DerivedMetricValue,
    FormulaVariable,
    FormulaVariableBinding,
)
from apps.business.services.counters import finite_decimal
from apps.business.services.formula_units import validate_formula_units
from apps.business.services.formulas import SafeFormulaEvaluator
from apps.business.services.utility_analytics import (
    READ_NUMERIC_HISTORY,
    UTILITY_CONSUMPTION,
    UTILITY_PRODUCTION,
    measurement_policy,
    scoped_utility_period,
)
from apps.capabilities.effective import feature_allows_device
from apps.catalog.models import Unit
from apps.configuration.models import EquipmentMeasurementBinding
from apps.devices.models import Device
from apps.metrics.models import DeviceModelMetric
from apps.organizations.models import Organization
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

FEATURE = "business.derived_calculation"
CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")
MAX_INPUTS = 12


def _datetime(value):
    if not isinstance(value, str):
        raise ValueError("A timestamp with an explicit offset is required.")
    result = parse_datetime(value)
    if result is None or timezone.is_naive(result):
        raise ValueError("A timestamp with an explicit offset is required.")
    return result


def validate_period(start, end):
    if (
        timezone.is_naive(start)
        or timezone.is_naive(end)
        or not timedelta(0) < end - start <= timedelta(days=31)
    ):
        raise ValueError("Use an offset-aware interval of at most 31 days.")


def _metric_contract(organization, device, measurement):
    if (
        device.organization_id != organization.pk
        or not device.is_active
        or not device.device_model.is_active
        or not device.site.is_active
        or device.site.organization_id != organization.pk
        or (
            device.location_id
            and (not device.location.is_active or device.location.site_id != device.site_id)
        )
        or measurement.device_model_id != device.device_model_id
        or not (measurement.is_active and measurement.metric.is_active)
        or measurement.metric.value_type != "NUMERIC"
        or not measurement.metric.canonical_unit_id
        or not measurement.metric.canonical_unit.is_active
    ):
        raise PermissionDenied("The configured measurement is outside the available scope.")
    metadata = measurement.metadata if isinstance(measurement.metadata, dict) else {}
    utility_role = metadata.get("utility_role", "consumption")
    if utility_role not in ("consumption", "production"):
        raise ValueError("Expected a consumption or production period input.")
    operation = UTILITY_PRODUCTION if utility_role == "production" else UTILITY_CONSUMPTION
    _, policy, _ = measurement_policy(measurement, operation)
    return {
        "device": str(device.public_id),
        "metric": str(measurement.public_id),
        "site": str(device.site.public_id),
        "location": str(device.location.public_id) if device.location_id else None,
        "unit": measurement.metric.canonical_unit.code,
        "operation": operation,
        "semantic": measurement.metric.semantic,
        "policy": policy,
    }


def _manifest_input(organization, item):
    if not isinstance(item, dict):
        raise ValueError("Each indicator input must be an object.")
    if item.keys() == {"asset", "role"}:
        role = EquipmentMeasurementBinding.objects.select_related(
            "asset__system__site",
            "asset__template",
            "device__site",
            "device__location",
            "device__device_model",
            "measurement__metric__canonical_unit",
        ).get(
            asset__public_id=UUID(item["asset"]),
            role=item["role"],
            asset__device__organization=organization,
            asset__is_active=True,
            asset__system__is_active=True,
            asset__template__is_active=True,
        )
        role.asset.clean()
        role.validate_for(role.asset)
        return role.device, role.measurement
    if item.keys() != {"device", "metric"}:
        raise ValueError("An input requires device and metric UUIDs or an equipment role.")
    device = Device.objects.select_related("site", "location", "device_model").get(
        organization=organization, public_id=UUID(item["device"])
    )
    measurement = DeviceModelMetric.objects.select_related("metric__canonical_unit").get(
        public_id=UUID(item["metric"]),
        device_model_id=device.device_model_id,
    )
    return device, measurement


@transaction.atomic
def configure_indicator(document, *, actor, organization_id, publish=False):
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied
    if (
        not isinstance(document, dict)
        or document.keys() != {"code", "name", "unit", "expression", "valid_from", "inputs"}
        or not isinstance(document["code"], str)
        or not CODE.fullmatch(document["code"])
        or not isinstance(document["name"], str)
        or not 1 <= len(document["name"].strip()) <= 255
        or not isinstance(document["unit"], str)
        or not 1 <= len(document["unit"]) <= 30
        or not isinstance(document["inputs"], dict)
        or not 1 <= len(document["inputs"]) <= MAX_INPUTS
        or any(not isinstance(name, str) or not CODE.fullmatch(name) for name in document["inputs"])
    ):
        raise ValueError("Provide an indicator definition and one to twelve named period inputs.")
    organization = Organization.objects.select_for_update(of=("self",)).get(
        public_id=organization_id, is_active=True, tenant__status="ACTIVE"
    )
    output = Unit.objects.get(code=document["unit"], is_active=True)
    valid_from = _datetime(document["valid_from"])
    inputs = {}
    for name, spec in sorted(document["inputs"].items()):
        device, measurement = _manifest_input(organization, spec)
        inputs[name] = (device, measurement, _metric_contract(organization, device, measurement))
    validate_formula_units(
        document["expression"], {name: val[2]["unit"] for name, val in inputs.items()}, output.code
    )

    metric = DerivedMetric.objects.filter(organization=organization, code=document["code"]).first()
    if metric and (
        metric.unit_id != output.pk
        or metric.name != document["name"].strip()
        or metric.calculation_type != "FORMULA"
        or not metric.is_active
    ):
        raise ValueError("Existing indicator identity, output unit or calculation type differs.")
    latest = metric.formulas.order_by("-version").first() if metric else None
    if latest and (
        valid_from < latest.valid_from
        or (
            valid_from == latest.valid_from
            and (
                latest.expression != document["expression"]
                or dict(latest.variables.values_list("name", "bindings__device_model_metric_id"))
                != {name: value[1].pk for name, value in inputs.items()}
                or dict(latest.variables.values_list("name", "bindings__device_id"))
                != {name: value[0].pk for name, value in inputs.items()}
            )
        )
    ):
        raise ValueError("Published definitions require strictly increasing effective times.")
    if not publish:
        return {"published": False, "inputs": len(inputs)}
    if latest and latest.valid_from == valid_from:
        return {"published": True, "formula": str(latest.public_id), "version": latest.version}
    if not metric:
        metric = DerivedMetric.objects.create(
            organization=organization,
            code=document["code"],
            name=document["name"].strip(),
            unit=output,
        )
    formula = DerivedMetricFormula.objects.create(
        derived_metric=metric,
        version=latest.version + 1 if latest else 1,
        expression=document["expression"],
        status="ACTIVE",
        valid_from=valid_from,
        created_by=actor,
    )
    for name, (device, measurement, _) in inputs.items():
        variable = FormulaVariable.objects.create(
            formula=formula, name=name, source_type="TELEMETRY_METRIC"
        )
        FormulaVariableBinding.objects.create(
            variable=variable,
            organization=organization,
            site_id=device.site_id,
            device=device,
            device_model_metric=measurement,
            valid_from=valid_from,
        )
    AuditWriter.write(
        category="CONFIGURATION",
        action="PUBLISH",
        actor_user=actor,
        organization=organization,
        object_type="DerivedMetricFormula",
        object_id=str(formula.public_id),
    )
    return {"published": True, "formula": str(formula.public_id), "version": formula.version}


def scoped_formula(organization, formula_id, *, lock=False):
    formulas = DerivedMetricFormula.objects
    if lock:
        formulas = formulas.select_for_update(of=("self",))
    return formulas.select_related("derived_metric__unit").get(
        public_id=formula_id,
        status="ACTIVE",
        derived_metric__is_active=True,
        derived_metric__calculation_type="FORMULA",
        derived_metric__organization=organization,
        derived_metric__unit__is_active=True,
    )


def _authorized_inputs(user, organization, formula, *, site, location, start, end, write=False):
    validate_period(start, end)
    if (
        start < formula.valid_from
        or (formula.valid_to and end > formula.valid_to)
        or (
            write
            and formula.derived_metric.formulas.filter(
                status="ACTIVE", version__gt=formula.version, valid_from__lt=end
            ).exists()
        )
    ):
        raise ValueError("The period crosses the effective bounds of this definition.")
    inputs = []
    variables = list(formula.variables.order_by("name")[: MAX_INPUTS + 1])
    if not 1 <= len(variables) <= MAX_INPUTS:
        raise ValueError("The indicator requires one to twelve inputs.")
    for variable in variables:
        if variable.source_type != "TELEMETRY_METRIC" or not variable.required:
            raise ValueError("Only required telemetry period inputs are supported.")
        bindings = list(
            variable.bindings.filter(
                is_active=True,
                valid_from__lte=start,
            ).select_related(
                "device__site",
                "device__location",
                "device__device_model",
                "device_model_metric__metric__canonical_unit",
            )[:2]
        )
        if len(bindings) != 1:
            raise PermissionDenied
        binding = bindings[0]
        device, measurement = binding.device, binding.device_model_metric
        if (
            binding.organization_id != organization.pk
            or device is None
            or measurement is None
            or binding.site_id != device.site_id
            or (binding.valid_to and end > binding.valid_to)
            or (site and site.pk != device.site_id)
            or (location and location.pk != device.location_id)
        ):
            raise PermissionDenied
        contract = _metric_contract(organization, device, measurement)
        if not feature_allows_device(
            user, organization, device, FEATURE, "business.view_derivedmetric"
        ) or not feature_allows_device(
            user, organization, device, contract["operation"], READ_NUMERIC_HISTORY
        ):
            raise PermissionDenied
        if write and not feature_allows_device(
            user, organization, device, FEATURE, "business.add_derivedmetricvalue"
        ):
            raise PermissionDenied
        inputs.append((variable.name, device, measurement, contract))
    validate_formula_units(
        formula.expression,
        {name: item["unit"] for name, _, _, item in inputs},
        formula.derived_metric.unit.code,
    )
    return inputs


def _calculate(expression, values):
    if any(val is None for val in values.values()):
        return None, CalculationQuality.INSUFFICIENT_DATA
    try:
        with localcontext() as context:
            context.prec = 42
            result = finite_decimal(SafeFormulaEvaluator.evaluate(expression, values))
            scaled = result.quantize(Decimal("0.000000000001"))
            if abs(scaled) >= Decimal(10) ** 18:
                raise ValueError("Result outside storage precision.")
            return scaled, CalculationQuality.GOOD
    except (ValueError, DecimalException):
        return None, CalculationQuality.CALCULATION_ERROR


@transaction.atomic
def run_indicator(user, organization, formula_id, *, site=None, location=None, start, end):
    formula = scoped_formula(organization, formula_id, lock=True)
    inputs = _authorized_inputs(
        user, organization, formula, site=site, location=location, start=start, end=end, write=True
    )
    values, evidence = {}, {}
    for name, device, measurement, contract in inputs:
        period = scoped_utility_period(
            user,
            organization,
            device,
            measurement.public_id,
            feature=contract["operation"],
            start=start,
            end=end,
        )
        values[name] = period["quantity"]
        evidence[name] = {
            **contract,
            "quantity": period["quantity"],
            "completeness": period["completeness"],
            "rollovers": period["rollovers"],
        }
    snapshot = {
        "format": "period-indicator.v1",
        "tenant": str(organization.tenant.public_id),
        "definition": str(formula.public_id),
        "expression": formula.expression,
        "output_unit": formula.derived_metric.unit.code,
        "inputs": evidence,
    }
    prior = (
        DerivedMetricValue.objects.filter(
            organization=organization,
            derived_metric=formula.derived_metric,
            formula=formula,
            period_start=start,
            period_end=end,
        )
        .order_by("-pk")
        .first()
    )
    if (
        prior
        and {key: val for key, val in prior.input_snapshot.items() if key != "run"} == snapshot
    ):
        return prior
    value, quality = _calculate(formula.expression, values)
    now = timezone.now()
    site_ids = {source[1].site_id for source in inputs}
    result_site_id = next(iter(site_ids)) if len(site_ids) == 1 else None
    run = CalculationRun.objects.create(
        organization=organization,
        site_id=result_site_id,
        period_start=start,
        period_end=end,
        status=quality,
        started_at=now,
        completed_at=now,
    )
    calculated = DerivedMetricValue.objects.create(
        organization=organization,
        site_id=result_site_id,
        derived_metric=formula.derived_metric,
        formula=formula,
        period_start=start,
        period_end=end,
        value=value,
        quality=quality,
        data_completeness=Decimal(sum(val is not None for val in values.values())) / len(values),
        input_snapshot={**snapshot, "run": str(run.public_id)},
    )
    AuditWriter.write(
        category="ANALYTICS",
        action="CALCULATE",
        actor_user=user,
        organization=organization,
        object_type="DerivedMetricValue",
        object_id=str(calculated.public_id),
        metadata={"quality": quality},
    )
    return calculated


def read_indicator(user, organization, result, *, site=None, location=None):
    if result.formula is None or result.derived_metric_id != result.formula.derived_metric_id:
        raise PermissionDenied
    formula = scoped_formula(organization, result.formula.public_id)
    inputs = _authorized_inputs(
        user,
        organization,
        formula,
        site=site,
        location=location,
        start=result.period_start,
        end=result.period_end,
    )
    _validate_recorded_result(organization, formula, result, inputs)
    return result


def _validate_recorded_result(organization, formula, result, inputs):
    recorded = result.input_snapshot
    if not isinstance(recorded, dict) or not isinstance(recorded.get("inputs"), dict):
        raise PermissionDenied
    if (
        result.organization_id != organization.pk
        or recorded.get("format") != "period-indicator.v1"
        or recorded.get("tenant") != str(organization.tenant.public_id)
        or recorded.get("definition") != str(formula.public_id)
        or recorded.get("expression") != formula.expression
        or recorded.get("output_unit") != formula.derived_metric.unit.code
    ):
        raise PermissionDenied
    if any(
        any(recorded["inputs"].get(name, {}).get(key) != value for key, value in contract.items())
        for name, _, _, contract in inputs
    ) or recorded["inputs"].keys() != {name for name, _, _, _ in inputs}:
        raise PermissionDenied


def authorize_indicator_period(user, organization, formula, *, site, location, start, end):
    _authorized_inputs(
        user, organization, formula, site=site, location=location, start=start, end=end
    )


def indicator_history(user, organization, formula, *, site, location, start, end, limit):
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("Use a history limit between 1 and 20.")
    inputs = _authorized_inputs(
        user, organization, formula, site=site, location=location, start=start, end=end
    )
    rows = list(
        DerivedMetricValue.objects.filter(
            organization=organization,
            derived_metric=formula.derived_metric,
            formula=formula,
            period_start__gte=start,
            period_end__lte=end,
            input_snapshot__format="period-indicator.v1",
        )
        .select_related("formula")
        .order_by("-period_end", "-pk")[: limit + 1]
    )
    for row in rows:
        _validate_recorded_result(organization, formula, row, inputs)
    return {"results": rows[:limit], "truncated": len(rows) > limit}
