import json
import re
from pathlib import Path
from uuid import UUID

from apps.audit.services.writer import AuditWriter
from apps.business.services.indicators import _datetime
from apps.configuration.models import EquipmentAsset
from apps.maintenance.models import MaintenancePlan
from apps.maintenance.services.orders import asset_device
from apps.organizations.models import Organization
from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction


class Command(BaseCommand):
    help = "Preview or publish a recurring time-based maintenance plan."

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
            if (
                not isinstance(raw, dict)
                or raw.keys() != {"asset", "code", "title", "anchor", "interval_days", "checklist"}
                or not isinstance(raw["code"], str)
                or not re.fullmatch(r"[A-Z][A-Z0-9_-]{0,63}", raw["code"])
                or not isinstance(raw["title"], str)
                or not 1 <= len(raw["title"].strip()) <= 180
                or type(raw["interval_days"]) is not int
                or not 1 <= raw["interval_days"] <= 365
            ):
                raise ValueError("Invalid maintenance plan manifest.")
            org = Organization.objects.select_for_update(of=("self",)).get(
                public_id=options["organization"],
                is_active=True,
                tenant__status="ACTIVE",
            )
            asset = EquipmentAsset.objects.get(
                public_id=UUID(raw["asset"]), device__organization=org
            )
            asset_device(org, asset)
            anchor = _datetime(raw["anchor"])
            defaults = {
                "title": raw["title"].strip(),
                "anchor": anchor,
                "interval_days": raw["interval_days"],
                "checklist": raw["checklist"],
            }
            plan = MaintenancePlan.objects.filter(asset=asset, code=raw["code"]).first()
            if plan:
                if not plan.is_active or any(
                    getattr(plan, key) != value for key, value in defaults.items()
                ):
                    raise ValueError("This plan already exists with different settings.")
            else:
                plan = MaintenancePlan(
                    asset=asset, code=raw["code"], next_due_at=anchor, **defaults
                )
                plan.full_clean()
                if options["publish"]:
                    plan.save()
                    AuditWriter.write(
                        category="MAINTENANCE",
                        action="PUBLISH",
                        actor_user=actor,
                        organization=org,
                        object_type="MaintenancePlan",
                        object_id=str(plan.public_id),
                    )
        except (ObjectDoesNotExist, PermissionDenied) as exc:
            raise CommandError("A scoped maintenance asset or actor is unavailable.") from exc
        except (OSError, ValueError, TypeError, AttributeError, ValidationError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            json.dumps(
                {
                    "published": options["publish"],
                    "plan": str(plan.public_id) if plan.pk else None,
                }
            )
        )
