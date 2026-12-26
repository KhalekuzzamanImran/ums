"""Publish and export a signed, installation-scoped vendor trust snapshot."""

import json
from uuid import UUID

from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.core.management.base import BaseCommand, CommandError

from licensing.signing import SignerUnavailable
from licensing.trust import envelope, publish_trust


class Command(BaseCommand):
    help = "Publish a signed trust snapshot for the selected installation record."

    def add_arguments(self, parser):
        parser.add_argument("--actor", required=True, help="Vendor operator username.")
        parser.add_argument(
            "--installation",
            required=True,
            type=int,
            help="Vendor installation record ID.",
        )
        parser.add_argument("--activate-key", action="append", default=[])
        parser.add_argument("--retire-key", action="append", default=[])
        actions = parser.add_mutually_exclusive_group()
        actions.add_argument("--revoke-license", type=UUID)
        actions.add_argument("--reinstate-license", type=UUID)
        parser.add_argument("--reason", default="")

    def handle(self, *args, **options):
        revoked = options["revoke_license"]
        reinstated = options["reinstate_license"]
        state = "REVOKED" if revoked else ("REINSTATED" if reinstated else None)
        try:
            actor = get_user_model().objects.get(username=options["actor"])
            record = publish_trust(
                actor=actor,
                installation_pk=options["installation"],
                activate_keys=options["activate_key"],
                retire_keys=options["retire_key"],
                license_id=revoked or reinstated,
                license_state=state,
                reason=options["reason"],
            )
        except SignerUnavailable as exc:
            raise CommandError("Vendor trust signer is unavailable.") from exc
        except (PermissionDenied, ObjectDoesNotExist, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(envelope(record)))
