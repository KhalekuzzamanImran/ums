"""Run the database qualification stages inside the Windows Docker runner."""

import argparse
import os
import select
import socket
import socketserver
import subprocess
import sys
from pathlib import Path
from threading import Thread

import django
from django.db import connection

PYTEST_ARGS = [
    "--ds=config.settings.test",
    "-o",
    "addopts=-q --strict-markers",
    "-o",
    "cache_dir=/tmp/common-ums-pytest-cache",
    "-ra",
    "-W",
    "error::django.core.paginator.UnorderedObjectListWarning",
    "-W",
    "error::ResourceWarning",
    "-W",
    "error::pytest.PytestUnraisableExceptionWarning",
    "--cov=apps",
    "--cov=api",
    "--cov=collectors",
    "--cov-report=term",
]
STAGES = {
    "postgres": ["-m", "not timescale"],
    "timescale": ["-m", "timescale"],
    "bms-timescale": [
        "-m",
        "timescale",
        "backend/tests/test_bms_vertical_slice.py::test_bms_collector_to_scoped_telemetry[timescale]",
    ],
    "indicator-alert": [
        "-m",
        "not timescale",
        "backend/tests/test_indicators.py::test_indicator_publication_execution_history_and_worker_scope",
    ],
    "runtime-maintenance": [
        "-m",
        "postgres",
        "backend/tests/test_maintenance_orders.py::test_runtime_plan_accumulates_counter_and_rejects_stale_or_reset_data",
    ],
    "provider-receipt": [
        "-m",
        "postgres",
        "backend/tests/test_provider_receipts.py::test_provider_receipts_authenticate_are_idempotent_and_reject_stale_or_conflicting",
    ],
    "dashboards-reports": [
        "-m",
        "postgres",
        "-vv",
        "-o",
        "faulthandler_timeout=240",
        "backend/tests/test_equipment_reports.py",
        "backend/tests/test_workspace_templates.py",
        "backend/tests/test_onboarding.py",
        "backend/tests/test_customer_scenarios.py",
    ],
    "ingestion": [
        "-m",
        "postgres and not timescale",
        "backend/tests/test_worker_tenant_scope.py",
        "backend/tests/test_scheduler_runtime.py",
        "backend/tests/test_bms_vertical_slice.py",
        "backend/tests/test_protocol_extensions.py",
    ],
    "migration-upgrade": [
        "-m",
        "postgres",
        "-vv",
        "backend/tests/test_onboarding_migration.py",
        "backend/tests/test_tenancy_migration.py",
    ],
    # Gate 4 benchmark: opt-in, outside the regression of record, no coverage tracing.
    "performance": [
        "--no-cov",
        "-s",
        "backend/benchmarks/test_reference_workload.py",
    ],
    "equipment-analytics": [
        "-m",
        "postgres",
        "backend/tests/test_equipment_analytics_and_dashboard.py::test_equipment_intensity_and_published_widgets_enforce_secondary_scope",
    ],
}


class DatabaseRelayServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class DatabaseLoopbackRelay(socketserver.BaseRequestHandler):
    """Mirror Docker's host-side loopback binding inside the shared namespace."""

    def handle(self):
        with socket.create_connection(("127.0.0.1", 5432), timeout=5) as database:
            database.settimeout(None)
            peers = {self.request: database, database: self.request}
            readers = list(peers)
            try:
                while readers:
                    ready, _, _ = select.select(readers, [], [])
                    for source in ready:
                        data = source.recv(65536)
                        if data:
                            peers[source].sendall(data)
                        else:
                            readers.remove(source)
                            peers[source].shutdown(socket.SHUT_WR)
            except ConnectionError:
                pass


def verify_database():
    os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings.test"
    django.setup()
    config = connection.settings_dict
    expected = ("common_ums_qualification", "common_ums_qualification", "127.0.0.1")
    configured = (config["NAME"], config["USER"], config["HOST"])
    if configured != expected or str(config["PORT"]) != "55432":
        raise SystemExit("Unexpected qualification database configuration.")
    if connection.creation._get_test_db_name() != "test_common_ums_qualification":
        raise SystemExit("Unexpected qualification test database name.")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT current_database(), current_user, current_setting(%s), "
            "host(inet_server_addr()), inet_server_port()",
            ["server_version_num"],
        )
        name, user, version, host, port = cursor.fetchone()
        cursor.execute(
            "SELECT default_version FROM pg_available_extensions WHERE name = %s",
            ["timescaledb"],
        )
        timescale = cursor.fetchone()
    connection.close()
    if (name, user, host) != expected or port != 5432:
        raise SystemExit("Unexpected qualification database identity.")
    if not 170000 <= int(version) < 180000 or timescale != ("2.32.1",):
        raise SystemExit("Unexpected PostgreSQL or available TimescaleDB version.")
    print(f"Verified PostgreSQL {version}, available TimescaleDB {timescale[0]}", flush=True)


def run_stages(stage):
    verify_database()
    for selection in ("postgres", "timescale") if stage == "all" else (stage,):
        print(f"Running qualification stage {selection}", flush=True)
        coverage_file = str(Path("/qualification") / f"{selection}.coverage")
        result = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "pytest", *PYTEST_ARGS, *STAGES[selection]],
            env={**os.environ, "COVERAGE_FILE": coverage_file},
            check=False,
        )
        if result.returncode:
            return result.returncode
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["all", *STAGES])
    stage = parser.parse_args().stage
    with DatabaseRelayServer(("127.0.0.1", 55432), DatabaseLoopbackRelay) as relay:
        worker = Thread(target=relay.serve_forever, daemon=True)
        worker.start()
        try:
            return run_stages(stage)
        finally:
            relay.shutdown()
            worker.join()


if __name__ == "__main__":
    sys.exit(main())
