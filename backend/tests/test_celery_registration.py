"""A dedicated collector worker must register the poll tasks it consumes.

Found by the distributed qualification: collector packages are not Django apps,
so `autodiscover_tasks()` missed them and a `-Q collector.modbus` worker
discarded every poll message as an unregistered task.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

PROBE = """
import json
import django
django.setup()
from config.celery import app
app.loader.import_default_modules()
print(json.dumps(sorted(name for name in app.tasks if not name.startswith("celery."))))
"""


def _worker_registry():
    backend = Path(__file__).resolve().parents[1]
    result = subprocess.run(  # noqa: S603 - fixed interpreter and probe
        [sys.executable, "-c", PROBE],
        cwd=backend,
        env={**os.environ, "PYTHONPATH": str(backend)},
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    return set(json.loads(result.stdout.strip().splitlines()[-1]))


def test_fresh_worker_registers_collector_and_scheduler_tasks():
    registered = _worker_registry()
    assert {
        "collectors.modbus.execute_poll_run",
        "collectors.snmp.execute_poll_run",
        "apps.scheduler.tasks.dispatch_due_schedules",
        "apps.scheduler.tasks.recover_stale_runs",
    } <= registered
