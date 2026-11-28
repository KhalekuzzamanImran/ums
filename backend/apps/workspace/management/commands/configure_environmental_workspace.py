import json
from pathlib import Path
from uuid import UUID

from apps.organizations.models import Organization
from apps.workspace.services import save_workspace
from apps.workspace.templates import environmental_workspace
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Create an environmental dashboard draft from explicit measurement bindings."

    def add_arguments(self, parser):
        parser.add_argument("bindings", type=Path)
        parser.add_argument("--actor", type=UUID, required=True)
        parser.add_argument("--organization", type=UUID, required=True)
        parser.add_argument("--device", type=UUID, required=True)
        parser.add_argument("--publish", action="store_true")

    def handle(self, *args, **options):
        users = get_user_model().objects
        try:
            definition = environmental_workspace(
                options["device"], json.loads(options["bindings"].read_text(encoding="utf-8"))
            )
            revision = save_workspace(
                options["organization"],
                definition,
                actor=users.get(public_id=options["actor"]),
                publish=options["publish"],
            )
        except (
            ValueError,
            OSError,
            PermissionDenied,
            Organization.DoesNotExist,
            users.model.DoesNotExist,
        ) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(str(revision.public_id))
