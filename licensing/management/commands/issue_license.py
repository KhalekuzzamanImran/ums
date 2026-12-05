import json
import os
from getpass import getpass
from pathlib import Path
from uuid import UUID

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from django.contrib.auth import authenticate
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.core.management.base import BaseCommand, CommandError

from licensing.activation import parse_request
from licensing.issuance import issue, response


class Command(BaseCommand):
    help = "Issue a vendor license using a signing key mounted outside the repository."

    def add_arguments(self, parser):
        parser.add_argument("--operator", required=True)
        parser.add_argument("--installation", required=True, type=int)
        parser.add_argument("--plan", required=True, type=int)
        parser.add_argument("--request-id", required=True, type=UUID)
        parser.add_argument("--expires-at", required=True, type=int)
        parser.add_argument("--activation-request", type=Path, required=True)
        parser.add_argument("--output", required=True, type=Path)

    def handle(self, **options):
        try:
            actor = authenticate(username=options["operator"], password=getpass("Vendor operator password: "))
            if actor is None or not actor.has_perm("licensing.sign_license"):
                raise PermissionDenied
            key_file = Path(os.environ["VENDOR_SIGNING_KEY_FILE"])
            key_id = os.environ["VENDOR_SIGNING_KEY_ID"]
            with key_file.open("rb") as stream:
                key = load_pem_private_key(stream.read(16384), password=None)
            if not isinstance(key, Ed25519PrivateKey) or not 1 <= len(key_id) <= 80:
                raise ValueError("Invalid Ed25519 signer or key identifier.")
            with options["activation_request"].open("rb") as stream:
                activation = parse_request(stream.read(4097))
            record = issue(
                actor=actor,
                installation_pk=options["installation"], plan_pk=options["plan"],
                request_id=options["request_id"], expires_at=options["expires_at"],
                key_id=key_id, signer=key, activation=activation,
            )
            descriptor = os.open(options["output"], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(response(record), stream)
                stream.write("\n")
        except (KeyError, OSError, PermissionDenied, ObjectDoesNotExist, ValueError) as exc:
            raise CommandError("Issuance or export failed. Retry with the same request ID after correcting the error.") from exc
        self.stdout.write(self.style.SUCCESS(f"Exported license sequence {record.sequence}."))
