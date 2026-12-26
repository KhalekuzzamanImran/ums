import json
import os
from pathlib import Path
from uuid import UUID

from apps.common.secret_files import open_owner_only
from apps.edge.services import (
    change_credential,
    publish_controller,
    publish_endpoint,
    register_collector,
    remove_assignment,
)
from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction


def _write_credentials(path, collector_id, token):
    # Owner-only on POSIX (0600) and on Windows (explicit DACL) before the token is written.
    descriptor = open_owner_only(path)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump({"collector": str(collector_id), "token": token}, stream)
        stream.write("\n")


class Command(BaseCommand):
    help = "Register, publish to, rotate, or revoke a site edge collector."

    def add_arguments(self, parser):
        parser.add_argument("--actor", type=UUID, required=True)
        parser.add_argument("--tenant", type=UUID, required=True)
        actions = parser.add_subparsers(dest="action", required=True)
        register = actions.add_parser("register")
        register.add_argument("--site", type=UUID, required=True)
        register.add_argument("--name", required=True)
        register.add_argument("--credential-out", type=Path, required=True)
        publish = actions.add_parser("publish")
        publish.add_argument("--collector", type=UUID, required=True)
        publish.add_argument("--controller", type=UUID, required=True)
        add = actions.add_parser("publish-assignment")
        add.add_argument("--collector", type=UUID, required=True)
        add.add_argument("--controller", type=UUID, required=True)
        endpoint = actions.add_parser("publish-endpoint")
        endpoint.add_argument("--collector", type=UUID, required=True)
        endpoint.add_argument("--endpoint", type=UUID, required=True)
        remove = actions.add_parser("remove-assignment")
        remove.add_argument("--collector", type=UUID, required=True)
        remove.add_argument("--assignment", type=UUID, required=True)
        rotate = actions.add_parser("rotate")
        rotate.add_argument("--collector", type=UUID, required=True)
        rotate.add_argument("--credential-out", type=Path, required=True)
        revoke = actions.add_parser("revoke")
        revoke.add_argument("--collector", type=UUID, required=True)

    def handle(self, *args, **options):
        try:
            actor = get_user_model().objects.get(public_id=options["actor"])
            result = self._configure(actor, options)
        except (OSError, ValueError, ValidationError, PermissionDenied, ObjectDoesNotExist) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, sort_keys=True))

    @transaction.atomic
    def _configure(self, actor, options):
        tenant_id = options["tenant"]
        action = options["action"]
        if action == "register":
            collector, token = register_collector(
                actor=actor, tenant_id=tenant_id, site_id=options["site"], name=options["name"]
            )
            collector_id = collector.public_id
            _write_credentials(options["credential_out"], collector_id, token)
        else:
            collector_id = options["collector"]
            if action == "remove-assignment":
                remove_assignment(
                    actor=actor,
                    tenant_id=tenant_id,
                    collector_id=collector_id,
                    assignment_id=options["assignment"],
                )
                return {"collector": str(collector_id), "action": action}
            if action == "publish-endpoint":
                revision = publish_endpoint(
                    actor=actor,
                    tenant_id=tenant_id,
                    collector_id=collector_id,
                    endpoint_id=options["endpoint"],
                )
                return {
                    "collector": str(collector_id),
                    "revision": revision.number,
                    "assignment": revision.payload["assignment_id"],
                    "protocol": revision.payload["protocol"],
                }
            if action in ("publish", "publish-assignment"):
                revision = publish_controller(
                    actor=actor,
                    tenant_id=tenant_id,
                    collector_id=collector_id,
                    controller_id=options["controller"],
                    additive=action == "publish-assignment",
                )
                result = {"collector": str(collector_id), "revision": revision.number}
                if action == "publish-assignment":
                    result["assignment"] = revision.payload["assignment_id"]
                return result
            token = change_credential(
                actor=actor,
                tenant_id=tenant_id,
                collector_id=collector_id,
                revoke=action == "revoke",
            )
            if token:
                _write_credentials(options["credential_out"], collector_id, token)
        return {"collector": str(collector_id), "action": action}
