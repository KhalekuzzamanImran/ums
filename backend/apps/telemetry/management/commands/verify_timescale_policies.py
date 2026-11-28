from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from .configure_timescale import TABLES


class Command(BaseCommand):
    help = "Verify historical hypertables, partition keys and baseline policies."

    def handle(self, *args, **options):
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'")
            if cursor.fetchone() is None:
                raise CommandError("TimescaleDB extension is missing.")
            cursor.execute(
                """
                SELECT hypertable_name
                FROM timescaledb_information.dimensions
                WHERE hypertable_schema = current_schema()
                  AND hypertable_name = ANY(%s)
                  AND dimension_type = 'Time' AND column_name = 'observed_at'
                """,
                [list(TABLES)],
            )
            missing = set(TABLES) - {row[0] for row in cursor.fetchall()}
            if missing:
                raise CommandError(f"Missing observed_at time hypertables: {sorted(missing)}")
            cursor.execute(
                """
                SELECT hypertable_name, proc_name,
                       CASE proc_name
                         WHEN 'policy_compression'
                           THEN (config->>'compress_after')::interval = INTERVAL '7 days'
                         WHEN 'policy_retention'
                           THEN (config->>'drop_after')::interval = INTERVAL '180 days'
                       END
                FROM timescaledb_information.jobs
                WHERE hypertable_schema = current_schema() AND hypertable_name = ANY(%s)
                  AND proc_name IN ('policy_compression', 'policy_retention') AND scheduled
                """,
                [list(TABLES)],
            )
            found = {(table, job) for table, job, expected in cursor.fetchall() if expected}
        missing_jobs = {
            (table, job) for table in TABLES for job in ("policy_compression", "policy_retention")
        } - found
        if missing_jobs:
            raise CommandError(f"Missing expected Timescale policies: {sorted(missing_jobs)}")
        self.stdout.write(
            self.style.SUCCESS("Telemetry hypertables and baseline policies verified")
        )
