import secrets

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from licensing.api import token_digest
from licensing.models import ApiCredential, AuditEvent


class Command(BaseCommand):
    help = "Create a vendor API credential. The token is printed once and never stored."

    def add_arguments(self, parser):
        parser.add_argument("--operator", required=True)
        parser.add_argument("--name", required=True)

    def handle(self, **options):
        try:
            operator = get_user_model().objects.get(username=options["operator"], is_active=True)
        except get_user_model().DoesNotExist as exc:
            raise CommandError("Unknown or inactive operator.") from exc
        token = secrets.token_urlsafe(48)
        credential = ApiCredential.objects.create(
            operator=operator, name=options["name"][:120], digest=token_digest(token)
        )
        AuditEvent.objects.create(
            actor=operator, action="credential.created", target=str(credential.pk)
        )
        self.stdout.write(token)
