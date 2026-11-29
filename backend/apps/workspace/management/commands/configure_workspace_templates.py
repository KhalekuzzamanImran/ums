import json
from pathlib import Path
from uuid import UUID

from apps.organizations.models import Organization
from apps.workspace.models import WorkspaceRevision
from apps.workspace.template_catalog import (
    apply_templates,
    catalog,
    preview_templates,
    template_readiness,
    workspace_history,
)
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = (
        "Discover dashboard templates, preview a template manifest, save it as a draft "
        "workspace revision, publish it explicitly, or report readiness and history."
    )

    def add_arguments(self, parser):
        parser.add_argument("document", type=Path, nargs="?")
        parser.add_argument("--actor", type=UUID)
        parser.add_argument("--organization", type=UUID)
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--catalog", action="store_true", help="List available templates.")
        mode.add_argument("--preview", action="store_true", help="Render without saving.")
        mode.add_argument("--publish", action="store_true", help="Publish the rendered manifest.")
        mode.add_argument("--readiness", action="store_true", help="Report published readiness.")
        mode.add_argument("--history", action="store_true", help="List workspace revisions.")

    def _emit(self, value):
        self.stdout.write(json.dumps(value, indent=2, sort_keys=True, default=str))

    def handle(self, *args, **options):
        if options["catalog"]:
            self._emit(catalog())
            return
        organization = options["organization"]
        if organization is None:
            raise CommandError("--organization is required.")
        users = get_user_model().objects
        try:
            if options["history"]:
                self._emit(workspace_history(organization))
                return
            if options["readiness"]:
                org = Organization.objects.get(public_id=organization, is_active=True)
                revision = (
                    WorkspaceRevision.objects.filter(organization=org, published_at__isnull=False)
                    .order_by("-version")
                    .first()
                )
                if revision is None:
                    raise CommandError("The organization has no published workspace.")
                self._emit(template_readiness(org, revision.definition))
                return
            if options["document"] is None:
                raise CommandError("Provide a template manifest.")
            manifest = json.loads(options["document"].read_text(encoding="utf-8"))
            if options["preview"]:
                self._emit(preview_templates(organization, manifest))
                return
            if options["actor"] is None:
                raise CommandError("--actor is required to save a revision.")
            actor = users.get(public_id=options["actor"])
            result = apply_templates(
                organization, manifest, actor=actor, publish=options["publish"]
            )
        except (
            OSError,
            ValueError,
            PermissionDenied,
            ValidationError,
            Organization.DoesNotExist,
            users.model.DoesNotExist,
        ) as exc:
            raise CommandError(str(exc)) from exc
        self._emit(
            {
                "revision": result["revision"].public_id,
                "version": result["revision"].version,
                "published": result["revision"].published_at is not None,
                "created": result["created"],
                "readiness": result["readiness"],
            }
        )
