import json
import re
from datetime import timedelta
from pathlib import Path
from uuid import UUID

from apps.audit.services.writer import AuditWriter
from apps.business.services.counters import finite_decimal, rollover_limits
from apps.capabilities.effective import effective_capabilities, feature_allows_device
from apps.configuration.models import EquipmentAsset, EquipmentMeasurementBinding
from apps.maintenance.models import MaintenancePlan
from apps.maintenance.services.orders import FEATURE, asset_device
from apps.organizations.models import Organization
from apps.telemetry.models import LatestNumericTelemetry, QualityCode
from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

FIELDS = {
    "asset",
    "code",
    "title",
    "runtime_role",
    "runtime_threshold",
    "max_age_seconds",
    "max_gap_seconds",
    "modulus",
    "wrap_band",
    "evaluation_actor",
    "checklist",
}


class Command(BaseCommand):
    help = "Preview or publish runtime maintenance using an authorized equipment counter."

    def add_arguments(self, parser):
        parser.add_argument("manifest", type=Path)
        parser.add_argument("--actor", required=True, type=UUID)
        parser.add_argument("--organization", required=True, type=UUID)
        parser.add_argument("--publish", action="store_true")

    @transaction.atomic
    def handle(self, *args, **options):
        try:
            actor = get_user_model().objects.get(public_id=options["actor"])
            if not (actor.is_active and actor.is_superuser):
                raise PermissionDenied
            raw = json.loads(options["manifest"].read_text(encoding="utf-8"))
            result = self._configure(raw, options["organization"], actor, options["publish"])
        except (ObjectDoesNotExist, PermissionDenied) as exc:
            raise CommandError("A scoped equipment, counter, or actor is unavailable.") from exc
        except (OSError, ValueError, TypeError, AttributeError, ValidationError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, sort_keys=True))

    @staticmethod
    def _configure(raw, organization_id, actor, publish):
        if (
            not isinstance(raw, dict)
            or raw.keys() != FIELDS
            or not isinstance(raw["code"], str)
            or not re.fullmatch(r"[A-Z][A-Z0-9_-]{0,63}", raw["code"])
            or not isinstance(raw["title"], str)
            or not 1 <= len(raw["title"].strip()) <= 180
            or not isinstance(raw["runtime_role"], str)
            or not raw["runtime_role"]
            or not isinstance(raw["runtime_threshold"], str)
            or type(raw["max_age_seconds"]) is not int
            or type(raw["max_gap_seconds"]) is not int
            or not isinstance(raw["evaluation_actor"], str)
            or not isinstance(raw["checklist"], list)
        ):
            raise ValueError("Invalid runtime maintenance manifest.")
        threshold = finite_decimal(raw["runtime_threshold"])
        modulus, wrap_band = rollover_limits(raw["modulus"], raw["wrap_band"])
        if (
            threshold <= 0
            or not 1 <= raw["max_age_seconds"] <= 86400
            or not 1 <= raw["max_gap_seconds"] <= 86400
        ):
            raise ValueError("Runtime thresholds and data-age limits must be positive and bounded.")
        organization = Organization.objects.select_for_update(of=("self",)).get(
            public_id=organization_id, is_active=True, tenant__status="ACTIVE"
        )
        asset = EquipmentAsset.objects.select_related(
            "device__site",
            "device__location",
            "device__organization__tenant",
            "system__site",
            "template",
        ).get(public_id=UUID(raw["asset"]), device__organization=organization)
        asset_device(organization, asset)
        binding = EquipmentMeasurementBinding.objects.select_related(
            "device__site",
            "device__location",
            "measurement__metric__canonical_unit",
        ).get(asset=asset, role=raw["runtime_role"])
        binding.validate_for(asset)
        metric = binding.measurement.metric
        if (
            metric.semantic != "COUNTER"
            or metric.value_type != "NUMERIC"
            or metric.canonical_unit is None
            or not metric.canonical_unit.is_active
            or metric.canonical_unit.dimension not in {"time", "duration"}
        ):
            raise ValueError("The selected equipment role must be a numeric time counter.")
        evaluator = get_user_model().objects.get(
            public_id=UUID(raw["evaluation_actor"]), is_active=True
        )
        if FEATURE not in effective_capabilities(
            organization.tenant
        ).features or not feature_allows_device(
            evaluator,
            organization,
            binding.device,
            FEATURE,
            "telemetry.view_numerictelemetry",
        ):
            raise PermissionDenied(
                "The evaluation identity lacks current maintenance or source access."
            )
        now = timezone.now()
        scope = {
            "observed_tenant_id": organization.tenant.public_id,
            "observed_organization_id": organization.public_id,
            "observed_site_id": binding.device.site.public_id,
            "observed_location_id": (
                binding.device.location.public_id if binding.device.location_id else None
            ),
        }
        latest = LatestNumericTelemetry.objects.get(
            device=binding.device,
            device_model_metric=binding.measurement,
            quality=QualityCode.GOOD,
            **scope,
        )
        if latest.observed_at > now or now - latest.observed_at > timedelta(
            seconds=raw["max_age_seconds"]
        ):
            raise ValueError("A fresh runtime counter is required to establish the baseline.")
        defaults = {
            "title": raw["title"].strip(),
            "trigger_type": MaintenancePlan.TriggerType.RUNTIME,
            "interval_days": None,
            "anchor": now,
            "next_due_at": now,
            "checklist": raw["checklist"],
            "runtime_role": raw["runtime_role"],
            "runtime_threshold": threshold,
            "runtime_max_age_seconds": raw["max_age_seconds"],
            "runtime_max_gap_seconds": raw["max_gap_seconds"],
            "runtime_modulus": modulus,
            "runtime_wrap_band": wrap_band,
            "runtime_baseline_at": latest.observed_at,
            "runtime_baseline_value": finite_decimal(latest.value),
            "runtime_accumulated": 0,
            "runtime_last_observed_at": latest.observed_at,
            "evaluation_actor": evaluator,
        }
        plan = MaintenancePlan.objects.filter(asset=asset, code=raw["code"]).first()
        if plan:
            immutable = (
                "title",
                "trigger_type",
                "interval_days",
                "checklist",
                "runtime_role",
                "runtime_threshold",
                "runtime_max_age_seconds",
                "runtime_max_gap_seconds",
                "runtime_modulus",
                "runtime_wrap_band",
                "evaluation_actor",
            )
            if not plan.is_active or any(getattr(plan, key) != defaults[key] for key in immutable):
                raise ValueError("Existing plan differs; use a new code for a new policy.")
        else:
            plan = MaintenancePlan(asset=asset, code=raw["code"], **defaults)
            plan.full_clean()
            if publish:
                plan.save()
                AuditWriter.write(
                    category="MAINTENANCE",
                    action="PUBLISH",
                    actor_user=actor,
                    organization=organization,
                    object_type="MaintenancePlan",
                    object_id=str(plan.public_id),
                )
        return {"published": publish, "plan": str(plan.public_id) if plan.pk else None}
