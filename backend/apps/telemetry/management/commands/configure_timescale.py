from django.core.management.base import BaseCommand
from django.db import connection

SQL = [
    "CREATE EXTENSION IF NOT EXISTS timescaledb",
    (
        "SELECT create_hypertable('telemetry_numeric', 'observed_at', "
        "if_not_exists => TRUE, migrate_data => TRUE)"
    ),
    (
        "SELECT create_hypertable('telemetry_state', 'observed_at', "
        "if_not_exists => TRUE, migrate_data => TRUE)"
    ),
    (
        "ALTER TABLE telemetry_numeric SET (timescaledb.compress, "
        "timescaledb.compress_segmentby='device_id,device_model_metric_id', "
        "timescaledb.compress_orderby='observed_at DESC')"
    ),
    (
        "ALTER TABLE telemetry_state SET (timescaledb.compress, "
        "timescaledb.compress_segmentby='device_id,device_model_metric_id', "
        "timescaledb.compress_orderby='observed_at DESC')"
    ),
    "SELECT add_compression_policy('telemetry_numeric', INTERVAL '7 days', if_not_exists => TRUE)",
    "SELECT add_compression_policy('telemetry_state', INTERVAL '7 days', if_not_exists => TRUE)",
    "SELECT add_retention_policy('telemetry_numeric', INTERVAL '180 days', if_not_exists => TRUE)",
    "SELECT add_retention_policy('telemetry_state', INTERVAL '180 days', if_not_exists => TRUE)",
]


class Command(BaseCommand):
    help = (
        "Create Timescale hypertables and baseline compression/retention policies "
        "after Django migrations."
    )

    def handle(self, *args, **options):
        with connection.cursor() as cursor:
            for statement in SQL:
                cursor.execute(statement)
        self.stdout.write(self.style.SUCCESS("TimescaleDB telemetry policies configured"))
