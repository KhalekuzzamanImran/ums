"""Register the edge protocol entitlement codes in the vendor catalog (idempotent)."""

import json

from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist
from django.core.management.base import BaseCommand, CommandError

from licensing.edge_protocols import register_edge_protocol_features


class Command(BaseCommand):
    help = "Add edge.modbus, edge.snmp, edge.snmp.events and edge.mqtt to the catalog."

    def add_arguments(self, parser):
        parser.add_argument("--actor", required=True, help="Vendor operator username.")

    def handle(self, *args, **options):
        try:
            actor = get_user_model().objects.get(username=options["actor"], is_active=True)
        except ObjectDoesNotExist as exc:
            raise CommandError("Unknown or inactive operator.") from exc
        if not (actor.has_perm("licensing.add_productmodule") and actor.has_perm("licensing.add_productfeature")):
            raise CommandError("The operator may not change the product catalog.")
        try:
            created = register_edge_protocol_features(actor)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps({"created": created}))
