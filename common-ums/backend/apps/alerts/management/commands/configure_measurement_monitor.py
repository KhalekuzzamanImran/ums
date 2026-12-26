import json
import re
from pathlib import Path
from uuid import UUID

from apps.alerts.models import AlertRule, AlertSeverity, MeasurementMonitor
from apps.audit.services.writer import AuditWriter
from apps.devices.models import Device
from apps.metrics.models import DeviceModelMetric
from apps.organizations.models import Organization
from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone


class Command(BaseCommand):
    help = "Preview or publish a bounded missing, stale, communication or state monitor."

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
        except (OSError, ValueError, AttributeError, TypeError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result))

    @staticmethod
    def _configure(raw, organization_id, actor, publish):
        if (
            not isinstance(raw, dict)
            or raw.keys()
            != {
                "code",
                "name",
                "device",
                "metric",
                "condition",
                "severity",
                "max_age_seconds",
                "evaluation_interval",
                "abnormal_state",
            }
            or not isinstance(raw["code"], str)
            or not re.fullmatch(r"[A-Z][A-Z0-9_-]{0,63}", raw["code"])
            or not isinstance(raw["name"], str)
            or not 1 <= len(raw["name"].strip()) <= 200
            or raw["severity"] not in AlertSeverity.values
            or raw["condition"] not in MeasurementMonitor.Condition.values
            or type(raw["max_age_seconds"]) is not int
            or not 1 <= raw["max_age_seconds"] <= 86400
            or type(raw["evaluation_interval"]) is not int
            or not 5 <= raw["evaluation_interval"] <= 3600
            or not isinstance(raw["abnormal_state"], str)
            or len(raw["abnormal_state"]) > 512
            or (raw["condition"] == "STATE") != bool(raw["abnormal_state"])
        ):
            raise ValueError("Invalid measurement monitor manifest.")
        org = Organization.objects.select_for_update(of=("self",)).get(
            public_id=organization_id,
            is_active=True,
            tenant__status="ACTIVE",
        )
        device = Device.objects.get(
            public_id=UUID(raw["device"]),
            organization=org,
            is_active=True,
            site__organization=org,
            site__is_active=True,
        )
        metric = DeviceModelMetric.objects.get(
            public_id=UUID(raw["metric"]),
            device_model_id=device.device_model_id,
            is_active=True,
            metric__is_active=True,
        )
        if raw["condition"] == "STATE" and metric.metric.value_type != "STATE":
            raise ValueError("A state monitor requires a state measurement.")
        rule_fields = {
            "source_type": "DEVICE_HEALTH",
            "severity": raw["severity"],
            "name": raw["name"].strip(),
            "device": device,
            "site_id": device.site_id,
            "device_model_metric": metric,
        }
        monitor_fields = {
            key: raw[key]
            for key in ("condition", "max_age_seconds", "evaluation_interval", "abnormal_state")
        }
        if rule := AlertRule.objects.filter(organization=org, code=raw["code"]).first():
            monitor = getattr(rule, "monitor", None)
            if (
                not rule.is_active
                or not monitor
                or not monitor.is_active
                or any(getattr(rule, key) != value for key, value in rule_fields.items())
                or any(getattr(monitor, key) != value for key, value in monitor_fields.items())
            ):
                raise ValueError("Use a new code for different monitor settings.")
            return {"published": publish, "monitor": str(monitor.public_id)}
        if not publish:
            return {"published": False, "monitor": None}
        rule = AlertRule.objects.create(organization=org, code=raw["code"], **rule_fields)
        monitor = MeasurementMonitor.objects.create(
            rule=rule, next_check_at=timezone.now(), **monitor_fields
        )
        AuditWriter.write(
            category="ALERTS",
            action="PUBLISH",
            actor_user=actor,
            organization=org,
            object_type="MeasurementMonitor",
            object_id=str(monitor.public_id),
        )
        return {"published": True, "monitor": str(monitor.public_id)}
