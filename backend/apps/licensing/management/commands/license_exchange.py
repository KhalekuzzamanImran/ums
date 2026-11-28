import json
from pathlib import Path
from uuid import UUID

from apps.licensing.entitlements import evaluate_license
from apps.licensing.exchange import MAX_RESPONSE_BYTES, accept_response, export_request
from apps.licensing.models import Installation
from apps.licensing.transport import synchronize_license
from apps.tenancy.models import Tenant
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Exchange signed licenses online or offline and inspect local license status."

    def add_arguments(self, parser):
        parser.add_argument("--actor", type=UUID, required=True)
        parser.add_argument("--tenant", type=UUID, required=True)
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--export", action="store_true")
        mode.add_argument("--import-response", type=Path)
        mode.add_argument("--status", action="store_true")
        mode.add_argument("--sync", action="store_true")

    def handle(self, *args, **options):
        users = get_user_model().objects
        tenant_id = options["tenant"]
        try:
            actor = users.get(public_id=options["actor"])
            if not (actor.is_active and actor.is_superuser):
                raise PermissionDenied("Platform administrator required.")
            if options["export"]:
                result = export_request(tenant_id=tenant_id, actor=actor)
            elif options["import_response"]:
                with options["import_response"].open("rb") as stream:
                    raw = stream.read(MAX_RESPONSE_BYTES + 1)
                saved = accept_response(raw, tenant_id=tenant_id, actor=actor)
                result = {"license_id": str(saved.vendor_license_id), "sequence": saved.sequence}
            elif options["sync"]:
                saved = synchronize_license(tenant_id=tenant_id, actor=actor)
                result = {"license_id": str(saved.vendor_license_id), "sequence": saved.sequence}
            else:
                tenant = Tenant.objects.get(public_id=tenant_id)
                evaluation = evaluate_license(tenant)
                result = {"tenant_id": str(tenant_id), "status": evaluation.status}
        except (
            ValueError,
            OSError,
            PermissionDenied,
            Tenant.DoesNotExist,
            Installation.DoesNotExist,
            users.model.DoesNotExist,
        ) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, sort_keys=True))
