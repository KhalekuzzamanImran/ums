from uuid import UUID

from apps.tenancy.models import MembershipStatus, Tenant
from apps.tenancy.services import UNCHANGED, set_membership
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from django.utils.dateparse import parse_datetime


def timestamp(value):
    if value == "none":
        return None
    parsed = parse_datetime(value)
    if parsed is None or timezone.is_naive(parsed):
        raise ValueError("Use an ISO 8601 timestamp with an offset or 'none'.")
    return parsed


class Command(BaseCommand):
    help = "Set tenant eligibility as an identified platform administrator."

    def add_arguments(self, parser):
        for name in ("tenant", "user", "actor"):
            parser.add_argument(f"--{name}", type=UUID, required=True)
        parser.add_argument("--status", choices=MembershipStatus.values, required=True)
        parser.add_argument("--valid-from", type=timestamp, default=UNCHANGED)
        parser.add_argument("--valid-to", type=timestamp, default=UNCHANGED)

    def handle(self, *args, **options):
        users = get_user_model().objects
        try:
            actor = users.get(public_id=options["actor"])
            user = users.get(public_id=options["user"])
            member = set_membership(
                tenant_id=options["tenant"],
                user_id=user.pk,
                actor=actor,
                status=options["status"],
                valid_from=options["valid_from"],
                valid_to=options["valid_to"],
            )
        except (
            users.model.DoesNotExist,
            Tenant.DoesNotExist,
            ValidationError,
            PermissionDenied,
        ) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(str(member.public_id))
