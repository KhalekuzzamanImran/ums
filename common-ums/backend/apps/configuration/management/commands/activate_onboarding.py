import json
from pathlib import Path
from uuid import UUID

from apps.configuration.services.onboarding_activation import (
    activate_onboarding,
    preview_activation,
)
from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = (
        "Preview (default) or apply an explicit activation manifest: edge collectors and "
        "controller publication, alert rules, maintenance plans, report schedules and "
        "deactivation. Collector credentials are printed once and never stored."
    )

    def add_arguments(self, parser):
        parser.add_argument("document", type=Path)
        parser.add_argument("--actor", type=UUID, required=True)
        parser.add_argument("--apply", action="store_true")
        parser.add_argument(
            "--credential-out",
            type=Path,
            help="Write newly issued collector credentials to this private file.",
        )

    def handle(self, *args, **options):
        users = get_user_model().objects
        try:
            actor = users.get(public_id=options["actor"])
            document = json.loads(options["document"].read_text(encoding="utf-8"))
            if options["apply"]:
                if (
                    isinstance(document, dict)
                    and document.get("edge")
                    and not options["credential_out"]
                ):
                    raise CommandError("Edge activation requires --credential-out.")
                result = activate_onboarding(document, actor=actor)
            else:
                result = preview_activation(document, actor=actor)
        except (OSError, ValueError, PermissionDenied, ValidationError, ObjectDoesNotExist) as exc:
            raise CommandError(str(exc) or exc.__class__.__name__) from exc
        credentials = result.pop("collector_credentials", {})
        if credentials:
            options["credential_out"].write_text(json.dumps(credentials), encoding="utf-8")
            result["collector_credentials_written"] = sorted(credentials)
        self.stdout.write(json.dumps(result, indent=2, sort_keys=True, default=str))
