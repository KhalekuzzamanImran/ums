import json
from pathlib import Path
from uuid import UUID

from apps.devices.inventory import import_inventory
from apps.devices.models import BacnetController
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Import a validated BACnet point inventory without connecting to a device."

    def add_arguments(self, parser):
        parser.add_argument("document", type=Path)
        for field in ("actor", "tenant", "controller"):
            parser.add_argument(f"--{field}", type=UUID, required=True)

    def handle(self, *args, **options):
        users = get_user_model().objects
        try:
            actor = users.get(public_id=options["actor"])
            count = import_inventory(
                actor=actor,
                tenant_id=options["tenant"],
                controller_id=options["controller"],
                rows=json.loads(options["document"].read_text(encoding="utf-8")),
            )
        except (
            ValueError,
            OSError,
            ValidationError,
            PermissionDenied,
            BacnetController.DoesNotExist,
            users.model.DoesNotExist,
        ) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(str(count))
