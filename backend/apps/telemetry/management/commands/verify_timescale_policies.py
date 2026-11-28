from django.core.management.base import BaseCommand, CommandError
from django.db import connection


class Command(BaseCommand):
    help = "Verify TimescaleDB hypertables for telemetry."

    def handle(self, *args, **options):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT hypertable_name FROM timescaledb_information.hypertables "
                "WHERE hypertable_name IN ('telemetry_numeric','telemetry_state')"
            )
            names = {row[0] for row in cursor.fetchall()}
        missing = {"telemetry_numeric", "telemetry_state"} - names
        if missing:
            raise CommandError(f"Missing Timescale hypertables: {sorted(missing)}")
        self.stdout.write(self.style.SUCCESS("Telemetry hypertables are present"))
