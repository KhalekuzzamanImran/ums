import json
from pathlib import Path
from uuid import UUID

from apps.devices.bacnet_setup import configure_bacnet
from apps.devices.models import Device
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Preview an offline BACnet controller and metrics manifest. Use --apply to save it."

    def add_arguments(self, parser):
        parser.add_argument("document", type=Path)
        for field in ("actor", "tenant", "device"):
            parser.add_argument(f"--{field}", type=UUID, required=True)
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        users = get_user_model().objects
        try:
            result = configure_bacnet(
                actor=users.get(public_id=options["actor"]),
                tenant_id=options["tenant"],
                device_id=options["device"],
                document=json.loads(options["document"].read_text(encoding="utf-8")),
                apply=options["apply"],
            )
        except (
            OSError,
            ValueError,
            ValidationError,
            PermissionDenied,
            Device.DoesNotExist,
            users.model.DoesNotExist,
        ) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, sort_keys=True))
