import json
from pathlib import Path
from uuid import UUID

from apps.business.services.utility_rollups import configure_utility_rollup
from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Preview or publish an organization-owned, disjoint utility metering plan."

    def add_arguments(self, parser):
        parser.add_argument("manifest", type=Path)
        parser.add_argument("--actor", type=UUID, required=True)
        parser.add_argument("--organization", type=UUID, required=True)
        parser.add_argument("--publish", action="store_true")

    def handle(self, *args, **options):
        try:
            actor = get_user_model().objects.get(public_id=options["actor"])
            document = json.loads(options["manifest"].read_text(encoding="utf-8"))
            result = configure_utility_rollup(
                document,
                actor=actor,
                organization_id=options["organization"],
                publish=options["publish"],
            )
        except (ObjectDoesNotExist, PermissionDenied) as exc:
            raise CommandError(
                "A scoped rollup reference or platform actor is unavailable."
            ) from exc
        except (OSError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, sort_keys=True))
