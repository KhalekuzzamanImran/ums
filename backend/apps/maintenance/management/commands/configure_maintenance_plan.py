import json
from pathlib import Path
from uuid import UUID

from apps.maintenance.services.plans import configure_time_plan
from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Preview or publish a recurring time-based maintenance plan."

    def add_arguments(self, parser):
        parser.add_argument("manifest", type=Path)
        parser.add_argument("--actor", required=True, type=UUID)
        parser.add_argument("--organization", required=True, type=UUID)
        parser.add_argument("--publish", action="store_true")

    def handle(self, *args, **options):
        try:
            actor = get_user_model().objects.get(public_id=options["actor"])
            raw = json.loads(options["manifest"].read_text(encoding="utf-8"))
            plan, _ = configure_time_plan(
                raw,
                organization_id=options["organization"],
                actor=actor,
                publish=options["publish"],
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
