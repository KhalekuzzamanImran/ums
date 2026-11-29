import re
from collections import defaultdict
from decimal import Decimal
from uuid import UUID

from apps.audit.services.writer import AuditWriter
from apps.business.models import UtilityRollupRevision
from apps.business.services.utility_analytics import (
    ENERGY_TO_KWH,
    READ_NUMERIC_HISTORY,
    UTILITY_CONSUMPTION,
    UTILITY_PRODUCTION,
    measurement_policy,
    scoped_utility_period,
)
from apps.capabilities.effective import feature_allows_device
from apps.catalog.models import Unit, Utility
from apps.configuration.models import EquipmentMeasurementBinding
from apps.configuration.services.equipment import EQUIPMENT_FEATURE
from apps.devices.models import Device
from apps.metrics.models import DeviceModelMetric
from apps.organizations.models import Location, Organization, OrganizationUnit, Site
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, Q

OPERATIONS = {"consumption": UTILITY_CONSUMPTION, "production": UTILITY_PRODUCTION}
SCOPE_KINDS = {"organization", "concern", "site", "building", "floor", "system", "equipment"}
CODE = re.compile(r"[a-z][a-z0-9_-]{0,63}")
MAX_METERS = 24


def _public_id(value):
    try:
        return str(UUID(value))
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValueError("Use public UUIDs for rollup references.") from exc


def _unit_factor(source, target):
    if not source or not source.is_active:
        raise ValueError("The source requires an active engineering unit.")
    if source.pk == target.pk:
        return Decimal(1)
    if source.dimension == target.dimension == "energy" and (
        source.code in ENERGY_TO_KWH and target.code in ENERGY_TO_KWH
    ):
        return ENERGY_TO_KWH[source.code] / ENERGY_TO_KWH[target.code]
    raise ValueError("A meter unit is incompatible with the rollup unit.")


def _parse(document):
    if (
        not isinstance(document, dict)
        or document.keys() != {"code", "utility", "operation", "unit", "scope", "meters"}
        or not isinstance(document["code"], str)
        or not CODE.fullmatch(document["code"])
        or not isinstance(document["operation"], str)
        or document["operation"] not in OPERATIONS
        or not isinstance(document["meters"], list)
        or not 1 <= len(document["meters"]) <= MAX_METERS
        or not isinstance(document["unit"], str)
        or not 1 <= len(document["unit"]) <= 30
    ):
        raise ValueError("Provide a valid rollup code, utility, operation, unit, scope and meters.")
    scope = document["scope"]
    if (
        not isinstance(scope, dict)
        or scope.keys() != {"kind", "id"}
        or not isinstance(scope["kind"], str)
        or scope["kind"] not in SCOPE_KINDS
    ):
        raise ValueError("Select a supported rollup scope.")
    scope = {"kind": scope["kind"], "id": _public_id(scope["id"])}
    paths, sources, meters = set(), set(), []
    for meter in document["meters"]:
        if not isinstance(meter, dict) or meter.keys() != {"boundary", "device", "metric"}:
            raise ValueError("Each meter requires a boundary path, device and metric.")
        path = meter["boundary"]
        if (
            not isinstance(path, list)
            or not 1 <= len(path) <= 8
            or any(not isinstance(code, str) or not CODE.fullmatch(code) for code in path)
        ):
            raise ValueError("Use a bounded path of metering boundary codes.")
        device, metric = (_public_id(meter[field]) for field in ("device", "metric"))
        path = tuple(path)
        if (device, metric) in sources or any(
            path[: len(prior)] == prior or prior[: len(path)] == path for prior in paths
        ):
            raise ValueError("A rollup cannot include duplicate sources or overlapping boundaries.")
        paths.add(path)
        sources.add((device, metric))
        meters.append({"boundary": list(path), "device": device, "metric": metric})
    return {
        **document,
        "scope": scope,
        "meters": sorted(meters, key=lambda meter: meter["boundary"]),
    }


def _location_within(device, target):
    location, seen = device.location, set()
    while (
        location
        and location.pk not in seen
        and location.is_active
        and location.site_id == device.site_id
    ):
        if location.pk == target.pk:
            return True
        seen.add(location.pk)
        location = location.parent_location
    return False


def _check_scope(organization, device, binding, utility, scope, target):
    kind = scope["kind"]
    if kind in {"equipment", "system"}:
        assets = (
            {"asset__public_id": target}
            if kind == "equipment"
            else {"asset__system__public_id": target}
        )
        candidates = EquipmentMeasurementBinding.objects.filter(
            **assets,
            device=device,
            measurement=binding,
            asset__device__organization=organization,
            asset__device__is_active=True,
            asset__system__site=device.site,
            asset__system__utility=utility,
            asset__system__is_active=True,
            asset__is_active=True,
            asset__template__is_active=True,
        ).select_related(
            "asset__device",
            "asset__system__site",
            "asset__template",
            "device__location",
            "measurement__metric__canonical_unit",
        )
        for member in candidates.order_by("asset_id", "pk"):
            try:
                member.asset.clean()
                member.validate_for(member.asset)
            except ValidationError:
                continue
            return member.asset.device
    elif (
        (kind == "organization" and target == str(organization.public_id))
        or (kind == "concern" and target == device.site.concern_id)
        or (kind == "site" and target == device.site_id)
        or (kind in {"building", "floor"} and _location_within(device, target))
    ):
        return
    raise ValueError("A meter is outside the declared aggregation scope.")


def _scope_target(organization, scope):
    kind, public_id = scope["kind"], scope["id"]
    if kind == "concern":
        return OrganizationUnit.objects.get(
            public_id=public_id, organization=organization, type="CONCERN", is_active=True
        ).pk
    if kind == "site":
        return Site.objects.get(public_id=public_id, organization=organization, is_active=True).pk
    if kind in {"building", "floor"}:
        return Location.objects.get(
            public_id=public_id,
            site__organization=organization,
            site__is_active=True,
            location_type__iexact=kind,
            is_active=True,
        )
    return public_id


def _resolve(organization, config):
    utility = Utility.objects.get(public_id=_public_id(config["utility"]), is_active=True)
    target_unit = Unit.objects.get(code=config["unit"], is_active=True)
    target = _scope_target(organization, config["scope"])
    inputs = []
    for meter in config["meters"]:
        device = Device.objects.select_related("site", "location").get(
            Q(location__isnull=True) | Q(location__is_active=True, location__site_id=F("site_id")),
            public_id=meter["device"],
            organization=organization,
            site__organization=organization,
            site__is_active=True,
            is_active=True,
        )
        binding = DeviceModelMetric.objects.select_related("metric__canonical_unit").get(
            public_id=meter["metric"],
            device_model_id=device.device_model_id,
            is_active=True,
            metric__is_active=True,
            metric__value_type="NUMERIC",
        )
        asset_device = _check_scope(organization, device, binding, utility, config["scope"], target)
        source_unit = binding.metric.canonical_unit
        factor = _unit_factor(source_unit, target_unit)
        _, policy, _ = measurement_policy(binding, OPERATIONS[config["operation"]])
        provenance = {
            "device": meter["device"],
            "metric": meter["metric"],
            "boundary": meter["boundary"],
            "site": str(device.site.public_id),
            "location": str(device.location.public_id) if device.location_id else None,
            "source_unit": source_unit.code,
            "source_dimension": source_unit.dimension,
            "semantic": binding.metric.semantic,
            "policy": policy,
            "equipment_device": str(asset_device.public_id) if asset_device else None,
            "factor": str(factor),
        }
        inputs.append((device, binding, provenance, asset_device))
    return utility, target_unit, inputs


@transaction.atomic
def configure_utility_rollup(document, *, actor, organization_id, publish=False):
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied
    org = Organization.objects.select_for_update(of=("self",)).get(
        public_id=organization_id, is_active=True, tenant__status="ACTIVE"
    )
    config = _parse(document)
    utility, unit, inputs = _resolve(org, config)
    snapshot = {
        **config,
        "utility": str(utility.public_id),
        "unit_id": str(unit.public_id),
        "unit_dimension": unit.dimension,
        "provenance": [provenance for _, _, provenance, _ in inputs],
    }
    if not publish:
        return {"published": False, "meters": len(inputs)}
    latest = (
        UtilityRollupRevision.objects.filter(organization=org, code=config["code"])
        .order_by("-revision")
        .first()
    )
    if latest and latest.definition == snapshot:
        revision = latest
    else:
        revision = UtilityRollupRevision.objects.create(
            organization=org,
            code=config["code"],
            revision=latest.revision + 1 if latest else 1,
            definition=snapshot,
            published_by=actor,
        )
        AuditWriter.write(
            category="CONFIGURATION",
            action="PUBLISH",
            actor_user=actor,
            organization=org,
            object_type="UtilityRollupRevision",
            object_id=str(revision.public_id),
        )
    return {"published": True, "id": str(revision.public_id), "revision": revision.revision}


def _totals(amounts, allow_partial):
    measured = [amount for amount in amounts if amount is not None]
    if len(measured) == len(amounts):
        return sum(measured, Decimal(0)), "COMPLETE"
    if allow_partial and measured:
        return sum(measured, Decimal(0)), "PARTIAL"
    return None, "UNAVAILABLE"


def _summarize(results, allow_partial):
    amounts = [
        Decimal(row["quantity"]) * Decimal(row["factor"]) if row["quantity"] is not None else None
        for row in results
    ]
    quantity, completeness = _totals(amounts, allow_partial)
    by_site = defaultdict(list)
    for row, amount in zip(results, amounts, strict=True):
        by_site[row["site"]].append(amount)
    sites = []
    for site, values in sorted(by_site.items()):
        site_quantity, site_completeness = _totals(values, allow_partial)
        sites.append(
            {
                "site": site,
                "quantity": str(site_quantity) if site_quantity is not None else None,
                "completeness": site_completeness,
            }
        )
    sources = [
        {
            **row,
            "converted_quantity": str(amount) if amount is not None else None,
            "share_percent": str(amount * 100 / quantity)
            if completeness == "COMPLETE" and quantity
            else None,
        }
        for row, amount in zip(results, amounts, strict=True)
    ]
    return {
        "quantity": str(quantity) if quantity is not None else None,
        "completeness": completeness,
        "sites": sites,
        "sources": sources,
    }


def authorize_utility_rollup(user, organization, revision, *, site, location):
    if revision.organization_id != organization.pk:
        raise PermissionDenied
    config = revision.definition
    try:
        utility, unit, inputs = _resolve(organization, config)
        if (
            config["provenance"] != [provenance for _, _, provenance, _ in inputs]
            or config["unit_id"] != str(unit.public_id)
            or config["unit_dimension"] != unit.dimension
        ):
            raise PermissionDenied
    except (ObjectDoesNotExist, ValueError) as exc:
        raise PermissionDenied from exc
    feature = OPERATIONS[config["operation"]]

    def in_context(device):
        return (site is None or device.site_id == site.pk) and (
            location is None or device.location_id == location.pk
        )

    for device, _, _, asset_device in inputs:
        if (
            not in_context(device)
            or not feature_allows_device(user, organization, device, feature, READ_NUMERIC_HISTORY)
            or (
                asset_device is not None
                and any(
                    not in_context(member_device)
                    or not feature_allows_device(
                        user,
                        organization,
                        member_device,
                        EQUIPMENT_FEATURE,
                        "configuration.view_equipmentasset",
                    )
                    for member_device in (device, asset_device)
                )
            )
        ):
            raise PermissionDenied
    return utility, unit, inputs, feature


def read_utility_rollup(
    user, organization, revision, *, site, location, start, end, allow_partial, bucket_hours=None
):
    utility, unit, inputs, feature = authorize_utility_rollup(
        user, organization, revision, site=site, location=location
    )
    config = revision.definition
    results = [
        (
            provenance,
            scoped_utility_period(
                user,
                organization,
                device,
                binding.public_id,
                feature=feature,
                start=start,
                end=end,
                bucket_hours=bucket_hours,
            ),
        )
        for device, binding, provenance, _ in inputs
    ]
    summary = {
        "revision": revision.public_id,
        "version": revision.revision,
        "utility": utility.code,
        "operation": config["operation"],
        "unit": unit.code,
        "start": start,
        "end": end,
    }
    if bucket_hours is None:
        return {
            **summary,
            **_summarize(
                [_period_source(provenance, result) for provenance, result in results],
                allow_partial,
            ),
        }
    buckets = []
    for period in zip(*(result["buckets"] for _, result in results), strict=True):
        rows = [
            _period_source(provenance, point)
            for (provenance, _), point in zip(results, period, strict=True)
        ]
        buckets.append(
            {
                "start": period[0]["start"],
                "end": period[0]["end"],
                **_summarize(rows, allow_partial),
            }
        )
    return {**summary, "buckets": buckets}


def _period_source(provenance, period):
    return {
        **provenance,
        "quantity": period["quantity"],
        "completeness": period["completeness"],
        "rollovers": period["rollovers"],
    }
