import json
import re
from pathlib import Path
from uuid import UUID

from apps.alerts.models import AlertRule
from apps.alerts.services.numeric_evaluation import _policy
from apps.audit.services.writer import AuditWriter
from apps.business.services.counters import finite_decimal
from apps.devices.models import Device
from apps.metrics.models import DeviceModelMetric
from apps.organizations.models import Organization
from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

FIELDS = {
    "code",
    "name",
    "device",
    "metric",
    "severity",
    "operator",
    "threshold",
    "clear_operator",
    "clear_threshold",
    "duration_seconds",
    "clear_duration_seconds",
}


class Command(BaseCommand):
    help = "Preview or publish an audited numeric alert rule with an explicit clear condition."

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
            config = json.loads(options["manifest"].read_text(encoding="utf-8"))
            result = self._configure(config, actor, options["organization"], options["publish"])
        except (ObjectDoesNotExist, PermissionDenied) as exc:
            raise CommandError(
                "The platform actor or scoped configuration reference is unavailable."
            ) from exc
        except (OSError, AttributeError, TypeError, ValueError, ValidationError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, sort_keys=True))

    @staticmethod
    def _configure(config, actor, organization_id, publish):
        if (
            not isinstance(config, dict)
            or config.keys() != FIELDS
            or not isinstance(config["code"], str)
            or not re.fullmatch("[A-Z][A-Z0-9_-]{0,63}", config["code"])
            or not isinstance(config["name"], str)
            or not 1 <= len(config["name"].strip()) <= 200
            or any(
                type(config[key]) is not int
                for key in ("duration_seconds", "clear_duration_seconds")
            )
            or any(
                not isinstance(config[key], str)
                for key in (
                    "operator",
                    "clear_operator",
                    "severity",
                    "threshold",
                    "clear_threshold",
                )
            )
        ):
            raise ValueError("Invalid numeric alert manifest.")
        org = Organization.objects.select_for_update(of=("self",)).get(
            public_id=organization_id, is_active=True, tenant__status="ACTIVE"
        )
        device = Device.objects.select_related("site", "location").get(
            organization=org,
            site__organization=org,
            is_active=True,
            site__is_active=True,
            public_id=UUID(config["device"]),
        )
        if device.location_id and (
            device.location.site_id != device.site_id or not device.location.is_active
        ):
            raise ValueError("The device location is unavailable.")
        metric = DeviceModelMetric.objects.select_related("metric").get(
            public_id=UUID(config["metric"]),
            device_model_id=device.device_model_id,
            is_active=True,
            metric__is_active=True,
        )
        defaults = {
            "name": config["name"].strip(),
            "source_type": "TELEMETRY",
            "site": device.site,
            "device": device,
            "device_model_metric": metric,
            "severity": config["severity"],
            "operator": config["operator"],
            "clear_operator": config["clear_operator"],
            "threshold_value": finite_decimal(config["threshold"]),
            "clear_threshold_value": finite_decimal(config["clear_threshold"]),
            "duration_seconds": config["duration_seconds"],
            "clear_duration_seconds": config["clear_duration_seconds"],
        }
        rule = AlertRule.objects.filter(organization=org, code=config["code"]).first()
        if rule:
            if not rule.is_active or any(
                getattr(rule, key) != value for key, value in defaults.items()
            ):
                raise ValueError("An existing alert rule differs. Use a new code for new policy.")
        else:
            rule = AlertRule(organization=org, code=config["code"], **defaults)
        rule.full_clean(validate_unique=False, validate_constraints=False)
        _policy(rule)
        if publish and rule.pk is None:
            rule.save()
            AuditWriter.write(
                category="ALERTS",
                action="PUBLISH",
                actor_user=actor,
                organization=org,
                object_type="AlertRule",
                object_id=str(rule.public_id),
            )
        return {"published": publish, "rule": str(rule.public_id) if rule.pk else None}
