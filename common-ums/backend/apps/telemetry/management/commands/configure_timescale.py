from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

TABLES = ("telemetry_numeric", "telemetry_state")


def check_unique_indexes(cursor):
    for table in TABLES:
        cursor.execute("SELECT to_regclass(%s)", [table])
        if cursor.fetchone()[0] is None:
            raise CommandError(f"Historical table {table} is missing. Apply Django migrations.")
        cursor.execute(
            """
            SELECT indexrelid::regclass::text
            FROM pg_index
            WHERE indrelid = to_regclass(%s) AND indisunique
              AND NOT EXISTS (
                  SELECT 1
                  FROM unnest(indkey) WITH ORDINALITY AS key(attnum, ordinality)
                  JOIN pg_attribute a ON a.attrelid = indrelid AND a.attnum = key.attnum
                  WHERE key.ordinality <= indnkeyatts AND a.attname = 'observed_at'
              )
            """,
            [table],
        )
        incompatible = [name for (name,) in cursor.fetchall()]
        if incompatible:
            raise CommandError(f"Unique indexes on {table} omit observed_at: {incompatible}")


class Command(BaseCommand):
    help = "Convert historical telemetry and install the existing TimescaleDB policies."

    def add_arguments(self, parser):
        parser.add_argument("--check", action="store_true", help="Inspect unique indexes only.")

    def handle(self, *args, **options):
        with transaction.atomic(), connection.cursor() as cursor:
            if not options["check"]:
                for table in TABLES:
                    cursor.execute(
                        f"LOCK TABLE {connection.ops.quote_name(table)} IN ACCESS EXCLUSIVE MODE"
                    )
            check_unique_indexes(cursor)
            if options["check"]:
                self.stdout.write(
                    self.style.SUCCESS("Historical unique indexes include observed_at")
                )
                return
            cursor.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")
            for table in TABLES:
                cursor.execute(
                    "SELECT create_hypertable(%s::regclass, 'observed_at', "
                    "if_not_exists => TRUE, migrate_data => TRUE)",
                    [table],
                )
                cursor.execute(
                    f"ALTER TABLE {connection.ops.quote_name(table)} SET (timescaledb.compress, "
                    "timescaledb.compress_segmentby='device_id,device_model_metric_id', "
                    "timescaledb.compress_orderby='observed_at DESC')"
                )
                cursor.execute(
                    "SELECT add_compression_policy(%s::regclass, INTERVAL '7 days', "
                    "if_not_exists => TRUE)",
                    [table],
                )
                cursor.execute(
                    "SELECT add_retention_policy(%s::regclass, INTERVAL '180 days', "
                    "if_not_exists => TRUE)",
                    [table],
                )
        self.stdout.write(self.style.SUCCESS("TimescaleDB telemetry policies configured"))
