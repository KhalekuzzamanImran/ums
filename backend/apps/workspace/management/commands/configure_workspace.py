import json
from pathlib import Path
from uuid import UUID

from apps.organizations.models import Organization
from apps.workspace.services import save_workspace
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Validate and save a declarative workspace draft or published revision."

    def add_arguments(self, parser):
        parser.add_argument("document", type=Path)
        parser.add_argument("--actor", type=UUID, required=True)
        parser.add_argument("--organization", type=UUID, required=True)
        parser.add_argument("--publish", action="store_true")

    def handle(self, *args, **options):
        users = get_user_model().objects
        try:
            revision = save_workspace(
                options["organization"],
                json.loads(options["document"].read_text(encoding="utf-8")),
                actor=users.get(public_id=options["actor"]),
                publish=options["publish"],
            )
        except (
            OSError,
            ValueError,
            PermissionDenied,
            Organization.DoesNotExist,
            users.model.DoesNotExist,
        ) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(str(revision.public_id))
