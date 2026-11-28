from django.core.cache import cache
from django.core.management.base import BaseCommand, CommandError
from django.db import connection


class Command(BaseCommand):
    help = "Verify PostgreSQL/TimescaleDB and Redis dependencies."

    def handle(self, *args, **options):
        failures = []
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT extversion FROM pg_extension WHERE extname='timescaledb'")
                if cursor.fetchone() is None:
                    failures.append("TimescaleDB extension is missing")
        except Exception as exc:
            failures.append(f"Database check failed: {exc}")
        try:
            cache.set("runtime-check", "ok", 10)
            if cache.get("runtime-check") != "ok":
                failures.append("Redis cache read/write failed")
        except Exception as exc:
            failures.append(f"Redis check failed: {exc}")
        if failures:
            raise CommandError("; ".join(failures))
        self.stdout.write(self.style.SUCCESS("Runtime dependencies are healthy"))
