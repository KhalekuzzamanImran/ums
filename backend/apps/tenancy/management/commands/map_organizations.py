import json
from pathlib import Path

from apps.organizations.models import Organization
from apps.tenancy.models import Tenant
from apps.tenancy.services import map_organizations
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Inventory organization ownership or validate and apply an explicit UUID mapping."

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--inventory", action="store_true")
        mode.add_argument("--mapping", type=Path)
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--actor", help="Public UUID of the responsible platform administrator")

    def handle(self, *args, **options):
        apply = options["apply"]
        if options["inventory"]:
            if apply:
                raise CommandError("--apply requires --mapping.")
            organizations = Organization.objects.order_by("code").values(
                "public_id", "code", "is_active", "tenant__public_id"
            )
            tenants = Tenant.objects.order_by("code").values("public_id", "code", "status")
            self.stdout.write(
                json.dumps(
                    {"organizations": list(organizations), "tenants": list(tenants)}, default=str
                )
            )
            return

        try:
            actor = None
            if apply:
                if not options["actor"]:
                    raise CommandError("--apply requires --actor.")
                actor = get_user_model().objects.filter(public_id=options["actor"]).first()
            rows = json.loads(options["mapping"].read_text(encoding="utf-8"))
            changes = map_organizations(rows, apply=apply, actor=actor)
        except (OSError, ValueError, ValidationError, PermissionDenied) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps({"applied": apply, "changes": changes}))
