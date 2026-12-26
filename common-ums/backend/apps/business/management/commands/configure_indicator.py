import json
from pathlib import Path
from uuid import UUID

from apps.business.services.indicators import configure_indicator
from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Preview or publish a versioned calculation of authorized period measurements."

    def add_arguments(self, parser):
        parser.add_argument("manifest", type=Path)
        parser.add_argument("--actor", required=True, type=UUID)
        parser.add_argument("--organization", required=True, type=UUID)
        parser.add_argument("--publish", action="store_true")

    def handle(self, *args, **options):
        try:
            actor = get_user_model().objects.get(public_id=options["actor"])
            document = json.loads(options["manifest"].read_text(encoding="utf-8"))
            result = configure_indicator(
                document,
                actor=actor,
                organization_id=options["organization"],
                publish=options["publish"],
            )
        except (ObjectDoesNotExist, PermissionDenied) as exc:
            raise CommandError(
                "The platform actor or scoped indicator reference is unavailable."
            ) from exc
        except (OSError, AttributeError, TypeError, ValueError, ValidationError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, sort_keys=True))
