import json
from pathlib import Path
from uuid import UUID

from apps.devices.protocol_setup import configure_protocol
from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Preview, stage, or publish a read-only protocol commissioning manifest."

    def add_arguments(self, parser):
        parser.add_argument("manifest", type=Path)
        parser.add_argument("--actor", type=UUID, required=True)
        parser.add_argument("--tenant", type=UUID, required=True)
        parser.add_argument("--device", type=UUID, required=True)
        actions = parser.add_mutually_exclusive_group()
        actions.add_argument("--stage", dest="action", action="store_const", const="stage")
        actions.add_argument("--publish", dest="action", action="store_const", const="publish")
        parser.set_defaults(action="preview")

    def handle(self, *args, **options):
        try:
            actor = get_user_model().objects.get(public_id=options["actor"])
            document = json.loads(options["manifest"].read_text(encoding="utf-8"))
            result = configure_protocol(
                actor=actor,
                tenant_id=options["tenant"],
                device_id=options["device"],
                document=document,
                action=options["action"],
            )
        except (ObjectDoesNotExist, PermissionDenied) as exc:
            raise CommandError(
                "The commissioning actor or a scoped reference is unavailable."
            ) from exc
        except (OSError, ValueError, ValidationError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, sort_keys=True))
