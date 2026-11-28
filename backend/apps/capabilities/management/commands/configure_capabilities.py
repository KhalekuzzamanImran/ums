import json
from pathlib import Path
from uuid import UUID

from apps.capabilities.services import configure_tenant, publish_catalog
from apps.tenancy.models import Tenant
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Publish the platform capability catalog or replace one tenant configuration."

    def add_arguments(self, parser):
        parser.add_argument("document", type=Path)
        parser.add_argument("--actor", type=UUID, required=True)
        parser.add_argument("--tenant", type=UUID)

    def handle(self, *args, **options):
        users = get_user_model().objects
        try:
            actor = users.get(public_id=options["actor"])
            document = json.loads(options["document"].read_text(encoding="utf-8"))
            if options["tenant"] is None:
                publish_catalog(document, actor=actor)
            else:
                if not isinstance(document, dict) or set(document) != {"modules", "features"}:
                    raise ValueError("Configuration requires modules and features.")
                configure_tenant(options["tenant"], actor=actor, **document)
        except (
            ValueError,
            OSError,
            ValidationError,
            PermissionDenied,
            Tenant.DoesNotExist,
            users.model.DoesNotExist,
        ) as exc:
            raise CommandError(str(exc)) from exc
