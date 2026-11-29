from datetime import UTC, date
from decimal import Decimal, localcontext
from uuid import UUID

from apps.audit.services.writer import AuditWriter
from apps.business.models import (
    CalculationRun,
    EmissionFactor,
    EmissionInventoryRevision,
    UtilityRollupRevision,
)
from apps.business.services.counters import finite_decimal
from apps.business.services.indicators import _datetime, validate_period
from apps.business.services.utility_rollups import (
    CODE,
    authorize_utility_rollup,
    read_utility_rollup,
)
from apps.capabilities.effective import feature_allows_device
from apps.organizations.models import Organization
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.db import transaction
from django.db.models import OuterRef, Subquery
from django.utils import timezone

FEATURE = "business.emissions"
METHODS = {"1": {"direct"}, "2": {"location_based", "market_based"}, "3": {"activity_based"}}
MAX_ACTIVITIES = 8
MAX_METERS = 48


def _uuid(value):
    if not isinstance(value, str):
        raise ValueError("Resource references must use public UUIDs.")
    return UUID(value)


def _load_rollup(organization, reference, operation):
    revision = UtilityRollupRevision.objects.get(
        public_id=_uuid(reference), organization=organization
    )
    if revision.definition["operation"] != operation:
        raise ValueError(f"The metering plan must use {operation}.")
    return revision


def _factor_snapshot(organization, reference, rollup):
    factor = EmissionFactor.objects.select_related("input_unit", "output_unit", "utility").get(
        public_id=_uuid(reference),
        organization=organization,
        is_active=True,
        input_unit__is_active=True,
        output_unit__is_active=True,
        utility__is_active=True,
    )
    if (
        str(factor.utility.public_id) != rollup.definition["utility"]
        or str(factor.input_unit.public_id) != rollup.definition["unit_id"]
        or factor.input_unit.code != rollup.definition["unit"]
        or factor.output_unit.dimension != "co2e"
        or not factor.source.strip()
        or not factor.factor.is_finite()
        or factor.factor < 0
        or (factor.valid_to and factor.valid_to <= factor.valid_from)
    ):
        raise ValueError("The factor requires matching activity units, CO2e output and a source.")
    return {
        "id": str(factor.public_id),
        "name": factor.name,
        "source": factor.source.strip(),
        "value": str(factor.factor),
        "input_unit": factor.input_unit.code,
        "output_unit": factor.output_unit.code,
        "output_unit_id": str(factor.output_unit.public_id),
        "valid_from": factor.valid_from.isoformat(),
        "valid_to": factor.valid_to.isoformat() if factor.valid_to else None,
    }


def _budget(raw):
    if raw is None:
        return None
    if not isinstance(raw, dict) or raw.keys() != {"start", "end", "maximum"}:
        raise ValueError("A target requires a period and an emissions ceiling.")
    start, end = (_datetime(raw[key]).astimezone(UTC) for key in ("start", "end"))
    validate_period(start, end)
    ceiling = finite_decimal(raw["maximum"])
    if not 0 <= ceiling < Decimal("1e24"):
        raise ValueError("Target maximum is outside the supported range.")
    return {"start": start.isoformat(), "end": end.isoformat(), "maximum": str(ceiling)}


def _definition(organization, document):
    if (
        not isinstance(document, dict)
        or document.keys()
        != {"code", "scope", "method", "category", "activities", "production", "target"}
        or not isinstance(document["code"], str)
        or not CODE.fullmatch(document["code"])
        or not isinstance(document["scope"], str)
        or document["scope"] not in METHODS
        or not isinstance(document["method"], str)
        or document["method"] not in METHODS[document["scope"]]
        or not isinstance(document["category"], str)
        or not CODE.fullmatch(document["category"])
        or not isinstance(document["activities"], list)
        or not 1 <= len(document["activities"]) <= MAX_ACTIVITIES
    ):
        raise ValueError(
            "Provide a supported scope, methodology, category and one to eight activities."
        )

    activities, streams, boundaries = [], set(), {}
    for item in document["activities"]:
        if not isinstance(item, dict) or item.keys() != {"rollup", "factor"}:
            raise ValueError("An activity requires a consumption plan and an emission factor.")
        revision = _load_rollup(organization, item["rollup"], "consumption")
        for source in revision.definition["provenance"]:
            stream = (source["device"], source["metric"])
            path = tuple(source["boundary"])
            prior = boundaries.setdefault((revision.definition["utility"], source["site"]), [])
            if stream in streams or any(
                path[: len(p)] == p or p[: len(path)] == path for p in prior
            ):
                raise ValueError(
                    "Emission activities cannot share sources or overlapping boundaries."
                )
            streams.add(stream)
            prior.append(path)
        factor = _factor_snapshot(organization, item["factor"], revision)
        if activities and factor["output_unit_id"] != activities[0]["factor"]["output_unit_id"]:
            raise ValueError("Every emission factor must use the same CO2e output unit.")
        activities.append({"rollup": str(revision.public_id), "factor": factor})
    production = document["production"]
    if production is not None:
        production = _load_rollup(organization, production, "production")
        if len(production.definition["meters"]) + len(streams) > MAX_METERS:
            raise ValueError("The inventory exceeds the total metering source limit.")
    if len(streams) > MAX_METERS:
        raise ValueError("The inventory exceeds the total metering source limit.")
    return {
        "scope": document["scope"],
        "method": document["method"],
        "category": document["category"],
        "activities": sorted(activities, key=lambda item: item["rollup"]),
        "production": str(production.public_id) if production else None,
        "target": _budget(document["target"]),
        "unit": activities[0]["factor"]["output_unit"],
    }


@transaction.atomic
def publish_emission_inventory(document, *, actor, organization_id, publish=False):
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied
    organization = Organization.objects.select_for_update(of=("self",)).get(
        public_id=organization_id, is_active=True, tenant__status="ACTIVE"
    )
    definition = _definition(organization, document)
    if not publish:
        return {"published": False, "activities": len(definition["activities"])}
    latest = (
        EmissionInventoryRevision.objects.filter(
            organization=organization,
            code=document["code"],
        )
        .order_by("-version")
        .first()
    )
    if latest and latest.definition == definition:
        revision = latest
    else:
        revision = EmissionInventoryRevision.objects.create(
            organization=organization,
            code=document["code"],
            definition=definition,
            version=latest.version + 1 if latest else 1,
            published_by=actor,
        )
        AuditWriter.write(
            category="CONFIGURATION",
            action="PUBLISH",
            actor_user=actor,
            organization=organization,
            object_type="EmissionInventoryRevision",
            object_id=str(revision.public_id),
        )
    return {"published": True, "revision": str(revision.public_id), "version": revision.version}


def authorize_emission_inventory(
    user, organization, revision, *, site=None, location=None, write=False
):
    if revision.organization_id != organization.pk:
        raise PermissionDenied
    references = [activity["rollup"] for activity in revision.definition["activities"]]
    production = revision.definition["production"]
    if production:
        references.append(production)
    try:
        plans = {
            reference: _load_rollup(
                organization, reference, "production" if reference == production else "consumption"
            )
            for reference in references
        }
    except (ObjectDoesNotExist, ValueError) as exc:
        raise PermissionDenied from exc
    for rollup in plans.values():
        _, _, inputs, _ = authorize_utility_rollup(
            user, organization, rollup, site=site, location=location
        )
        for device, _, _, _ in inputs:
            if not feature_allows_device(
                user, organization, device, FEATURE, "business.view_emissioninventoryresult"
            ) or (
                write
                and not feature_allows_device(
                    user, organization, device, FEATURE, "business.add_emissioninventoryresult"
                )
            ):
                raise PermissionDenied
    return plans


def factor_covers_period(factor, start, end):
    from datetime import datetime, time

    begin = datetime.combine(date.fromisoformat(factor["valid_from"]), time.min, UTC)
    finish = (
        datetime.combine(date.fromisoformat(factor["valid_to"]), time.min, UTC)
        if factor["valid_to"]
        else None
    )
    return start >= begin and (finish is None or end <= finish)


def _quantity(amount):
    return format(amount, "f") if amount is not None else None


def _evidence(user, organization, revision, plans, start, end, site, location):
    def read(reference):
        result = read_utility_rollup(
            user,
            organization,
            plans[reference],
            site=site,
            location=location,
            start=start,
            end=end,
            allow_partial=False,
        )
        return {
            "plan": reference,
            "quantity": result["quantity"],
            "unit": result["unit"],
            "status": result["completeness"],
            "sources": result["sources"],
        }

    definition = revision.definition
    entries, amounts = [], []
    for activity in definition["activities"]:
        factor = activity["factor"]
        reading = read(activity["rollup"])
        reason = (
            "NO_FACTOR_FOR_PERIOD"
            if not factor_covers_period(factor, start, end)
            else reading["status"]
        )
        amount = (
            Decimal(reading["quantity"]) * Decimal(factor["value"])
            if reason == "COMPLETE"
            else None
        )
        amounts.append(amount)
        entries.append(
            {"activity": reading, "factor": factor, "quantity": _quantity(amount), "status": reason}
        )
    complete = all(amount is not None for amount in amounts)
    total = sum(amounts, Decimal(0)) if complete else None
    production = read(definition["production"]) if definition["production"] else None
    intensity = None
    if production:
        quantity = Decimal(production["quantity"]) if production["quantity"] is not None else None
        intensity = {
            "value": _quantity(total / quantity if total is not None and quantity else None),
            "unit": f"{definition['unit']}/{production['unit']}",
            "status": "UNAVAILABLE"
            if total is None or quantity is None
            else "ZERO_DENOMINATOR"
            if not quantity
            else "COMPLETE",
        }
    target = definition["target"]
    comparison = None
    if (
        target
        and target["start"] == start.astimezone(UTC).isoformat()
        and target["end"] == end.astimezone(UTC).isoformat()
    ):
        ceiling = Decimal(target["maximum"])
        comparison = {
            "maximum": target["maximum"],
            "variance": _quantity(total - ceiling if total is not None else None),
            "status": "UNAVAILABLE" if total is None else "MET" if total <= ceiling else "EXCEEDED",
        }
    return {
        "tenant": str(organization.tenant.public_id),
        "scope": definition["scope"],
        "method": definition["method"],
        "category": definition["category"],
        "unit": definition["unit"],
        "quantity": _quantity(total),
        "status": "MEASURED"
        if complete
        else "INCOMPLETE"
        if any(amount is not None for amount in amounts)
        else "UNAVAILABLE",
        "activities": entries,
        "production": production,
        "intensity": intensity,
        "target": comparison,
    }


@transaction.atomic
def calculate_emission_inventory(
    user, organization, revision_id, *, start, end, site=None, location=None
):
    validate_period(start, end)
    revision = EmissionInventoryRevision.objects.select_for_update(of=("self",)).get(
        organization=organization,
        public_id=revision_id,
    )
    plans = authorize_emission_inventory(
        user, organization, revision, site=site, location=location, write=True
    )
    with localcontext() as context:
        context.prec = 48
        evidence = _evidence(user, organization, revision, plans, start, end, site, location)
    latest = revision.results.filter(period_start=start, period_end=end).order_by("-pk").first()
    if latest and latest.evidence == evidence:
        return latest
    now = timezone.now()
    run = CalculationRun.objects.create(
        organization=organization,
        period_start=start,
        period_end=end,
        started_at=now,
        completed_at=now,
        status=evidence["status"],
    )
    result = revision.results.create(
        period_start=start, period_end=end, calculation_run=run, evidence=evidence
    )
    AuditWriter.write(
        category="ANALYTICS",
        action="CALCULATE",
        actor_user=user,
        organization=organization,
        object_type="EmissionInventoryResult",
        object_id=str(result.public_id),
        metadata={"status": evidence["status"]},
    )
    return result


def read_emission_result(user, organization, result, *, site=None, location=None):
    if (
        result.evidence.get("tenant") != str(organization.tenant.public_id)
        or result.calculation_run.organization_id != organization.pk
    ):
        raise PermissionDenied
    authorize_emission_inventory(user, organization, result.inventory, site=site, location=location)
    return result


def emission_history(user, organization, revision, *, start, end, limit, site=None, location=None):
    validate_period(start, end)
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("Limit must be between 1 and 20.")
    authorize_emission_inventory(user, organization, revision, site=site, location=location)
    candidates = revision.results.filter(
        evidence__tenant=str(organization.tenant.public_id),
        calculation_run__organization=organization,
    )
    latest = (
        candidates.filter(period_start=OuterRef("period_start"), period_end=OuterRef("period_end"))
        .order_by("-pk")
        .values("pk")[:1]
    )
    rows = list(
        candidates.filter(
            period_start__gte=start,
            period_end__lte=end,
            pk=Subquery(latest),
        )
        .select_related("inventory")
        .order_by("-period_end", "-pk")[: limit + 1]
    )
    return {"results": rows[:limit], "truncated": len(rows) > limit}
