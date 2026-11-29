import json
from pathlib import Path
from uuid import UUID

from apps.configuration.services.equipment import configure_equipment
from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Preview a tenant's utility system and equipment asset. Use --apply to save."

    def add_arguments(self, parser):
        parser.add_argument("document", type=Path)
        parser.add_argument("--actor", type=UUID, required=True)
        parser.add_argument("--tenant", type=UUID, required=True)
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        try:
            actor = get_user_model().objects.get(public_id=options["actor"])
            result = configure_equipment(
                actor=actor,
                tenant_id=options["tenant"],
                document=json.loads(options["document"].read_text(encoding="utf-8")),
                apply=options["apply"],
            )
        except (OSError, ValueError, ValidationError, PermissionDenied, ObjectDoesNotExist) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, sort_keys=True))
