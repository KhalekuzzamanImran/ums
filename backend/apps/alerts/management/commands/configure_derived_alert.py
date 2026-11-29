import json
import re
from datetime import timedelta
from pathlib import Path
from uuid import UUID

from apps.alerts.models import AlertRule, AlertSeverity
from apps.alerts.services.derived_evaluation import _validate_rule
from apps.audit.services.writer import AuditWriter
from apps.business.models import DerivedMetric
from apps.business.services.counters import finite_decimal
from apps.business.services.indicators import authorize_indicator_period
from apps.organizations.models import Organization
from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

FIELDS = {
    "code",
    "name",
    "derived_metric",
    "site",
    "evaluation_actor",
    "evaluation_interval_seconds",
    "severity",
    "operator",
    "threshold",
    "clear_operator",
    "clear_threshold",
    "duration_seconds",
    "clear_duration_seconds",
    "max_age_seconds",
}


class Command(BaseCommand):
    help = "Preview or publish an audited, source-authorized derived indicator alert rule."

    def add_arguments(self, parser):
        parser.add_argument("manifest", type=Path)
        parser.add_argument("--actor", type=UUID, required=True)
        parser.add_argument("--organization", type=UUID, required=True)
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
            raise CommandError("A scoped reference or platform actor is unavailable.") from exc
        except (OSError, ValueError, AttributeError, TypeError, ValidationError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, sort_keys=True))

    @staticmethod
    def _configure(raw, organization_id, actor, publish):
        if (
            not isinstance(raw, dict)
            or raw.keys() != FIELDS
            or not isinstance(raw["code"], str)
            or not re.fullmatch(r"[A-Z][A-Z0-9_-]{0,63}", raw["code"])
            or not isinstance(raw["name"], str)
            or not 1 <= len(raw["name"].strip()) <= 200
            or raw["severity"] not in AlertSeverity.values
            or any(
                type(raw[key]) is not int
                for key in (
                    "duration_seconds",
                    "clear_duration_seconds",
                    "max_age_seconds",
                    "evaluation_interval_seconds",
                )
            )
            or not isinstance(raw["operator"], str)
            or not isinstance(raw["clear_operator"], str)
            or not isinstance(raw["threshold"], str)
            or not isinstance(raw["clear_threshold"], str)
            or (raw["site"] is not None and not isinstance(raw["site"], str))
        ):
            raise ValueError("Invalid derived alert manifest.")
        organization = Organization.objects.select_for_update(of=("self",)).get(
            public_id=organization_id, is_active=True, tenant__status="ACTIVE"
        )
        metric = DerivedMetric.objects.get(
            public_id=UUID(raw["derived_metric"]),
            organization=organization,
            is_active=True,
            calculation_type="FORMULA",
        )
        evaluation_actor = get_user_model().objects.get(
            public_id=UUID(raw["evaluation_actor"]), is_active=True
        )
        site = None
        if raw["site"] is not None:
            from apps.organizations.models import Site

            site = Site.objects.get(
                public_id=UUID(raw["site"]), organization=organization, is_active=True
            )
        formula = metric.formulas.get(status="ACTIVE")
        if formula.valid_from > timezone.now():
            raise ValueError("The indicator formula is not effective yet.")
        authorize_indicator_period(
            evaluation_actor,
            organization,
            formula,
            site=site,
            location=None,
            start=formula.valid_from,
            end=formula.valid_from + timedelta(microseconds=1),
        )
        defaults = {
            "name": raw["name"].strip(),
            "source_type": "DERIVED_METRIC",
            "derived_metric": metric,
            "site": site,
            "evaluation_actor": evaluation_actor,
            "evaluation_interval_seconds": raw["evaluation_interval_seconds"],
            "severity": raw["severity"],
            "operator": raw["operator"],
            "threshold_value": finite_decimal(raw["threshold"]),
            "clear_operator": raw["clear_operator"],
            "clear_threshold_value": finite_decimal(raw["clear_threshold"]),
            "duration_seconds": raw["duration_seconds"],
            "clear_duration_seconds": raw["clear_duration_seconds"],
            "max_age_seconds": raw["max_age_seconds"],
        }
        rule = AlertRule.objects.filter(organization=organization, code=raw["code"]).first()
        if rule:
            if not rule.is_active or any(
                getattr(rule, key) != value for key, value in defaults.items()
            ):
                raise ValueError("An existing rule differs. Use a new code for a new policy.")
        else:
            rule = AlertRule(organization=organization, code=raw["code"], **defaults)
        rule.full_clean(validate_unique=False, validate_constraints=False)
        _validate_rule(rule)
        if publish and rule.pk is None:
            rule.save()
            AuditWriter.write(
                category="ALERTS",
                action="PUBLISH",
                actor_user=actor,
                organization=organization,
                object_type="AlertRule",
                object_id=str(rule.public_id),
            )
        return {"published": publish, "rule": str(rule.public_id) if rule.pk else None}
