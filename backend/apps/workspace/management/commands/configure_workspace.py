import json
from pathlib import Path
from uuid import UUID

from apps.organizations.models import Organization
from apps.workspace.services import save_workspace
from apps.workspace.templates import utility_workspace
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
        parser.add_argument(
            "--utility-template",
            action="store_true",
            help="Render a utility dashboard from explicit device and measurement bindings.",
        )

    def handle(self, *args, **options):
        users = get_user_model().objects
        try:
            definition = json.loads(options["document"].read_text(encoding="utf-8"))
            if options["utility_template"]:
                definition = utility_workspace(definition)
            revision = save_workspace(
                options["organization"],
                definition,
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
