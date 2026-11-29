import json
from pathlib import Path
from uuid import UUID

from apps.configuration.services.equipment_catalog import configure_equipment_catalog
from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Preview or publish reusable utility catalog entries and equipment templates."

    def add_arguments(self, parser):
        parser.add_argument("manifest", type=Path)
        parser.add_argument("--actor", type=UUID, required=True)
        parser.add_argument("--publish", action="store_true")

    def handle(self, *args, **options):
        try:
            actor = get_user_model().objects.get(public_id=options["actor"])
            document = json.loads(options["manifest"].read_text(encoding="utf-8"))
            result = configure_equipment_catalog(document, actor=actor, publish=options["publish"])
        except (ObjectDoesNotExist, PermissionDenied) as exc:
            raise CommandError("A catalog reference or platform actor is unavailable.") from exc
        except (OSError, ValueError, ValidationError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, sort_keys=True))
