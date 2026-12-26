import json
from pathlib import Path
from uuid import UUID

from apps.configuration.models import OnboardingRevision
from apps.configuration.services.onboarding import (
    apply_onboarding,
    export_onboarding,
    onboarding_history,
    preview_onboarding,
)
from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = (
        "Preview (default) or apply a versioned customer onboarding manifest, or export "
        "and list applied onboarding revisions. Applying never activates collection, alert "
        "evaluation, maintenance plans or report schedules."
    )

    def add_arguments(self, parser):
        parser.add_argument("document", type=Path, nargs="?")
        parser.add_argument("--actor", type=UUID, required=True)
        parser.add_argument("--organization", type=UUID)
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--apply", action="store_true")
        mode.add_argument("--export", action="store_true")
        mode.add_argument("--history", action="store_true")
        parser.add_argument(
            "--publish-workspace",
            action="store_true",
            help="Publish the manifest's workspace instead of saving it as a draft.",
        )

    def handle(self, *args, **options):
        users = get_user_model().objects
        try:
            actor = users.get(public_id=options["actor"])
            if options["export"] or options["history"]:
                if options["organization"] is None:
                    raise CommandError("--organization is required.")
                function = export_onboarding if options["export"] else onboarding_history
                result = function(options["organization"], actor=actor)
            else:
                if options["document"] is None:
                    raise CommandError("Provide an onboarding manifest.")
                manifest = json.loads(options["document"].read_text(encoding="utf-8"))
                if options["apply"]:
                    result = apply_onboarding(
                        manifest, actor=actor, publish_workspace=options["publish_workspace"]
                    )
                else:
                    result = preview_onboarding(manifest, actor=actor)
        except (
            OSError,
            ValueError,
            PermissionDenied,
            ValidationError,
            ObjectDoesNotExist,
            OnboardingRevision.DoesNotExist,
        ) as exc:
            raise CommandError(str(exc) or exc.__class__.__name__) from exc
        self.stdout.write(json.dumps(result, indent=2, sort_keys=True, default=str))
