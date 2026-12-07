"""Crash recovery and capacity measurement for the durable buffer."""

import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from ums_edge.capacity import measure
from ums_edge.runtime import Buffer

WRITER = """
import sys, uuid
from ums_edge.runtime import Buffer
buffer = Buffer(sys.argv[1])
assignment = str(uuid.uuid4())
index = 0
while True:
    buffer.add_groups([{"assignment_id": assignment, "revision": 1,
                        "observations": [{"value": index, "pad": "x" * 2000}] * 50}])
    index += 1
    if index == 20:
        print("ready", flush=True)
"""


class CrashRecoveryTest(unittest.TestCase):
    def test_killed_writer_leaves_a_consistent_queue_of_complete_batches(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queue.sqlite3"
            child = subprocess.Popen([sys.executable, "-c", WRITER, str(path)], stdout=subprocess.PIPE,
                                     cwd=Path(__file__).resolve().parents[1], text=True)
            try:
                self.assertEqual(child.stdout.readline().strip(), "ready")
                time.sleep(0.3)
            finally:
                child.kill()  # abrupt termination mid-write, no cleanup handlers
                child.wait(10)
                child.stdout.close()
            buffer = Buffer(path)
            try:
                self.assertEqual(buffer.connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                rows = buffer.connection.execute("SELECT id, body FROM pending ORDER BY rowid").fetchall()
                self.assertGreaterEqual(len(rows), 20)
                for batch_id, body in rows:
                    data = json.loads(body)
                    self.assertEqual(data["batch_id"], batch_id)
                    self.assertEqual(len(data["groups"][0]["observations"]), 50)
                # FIFO order survives: the first committed batch is first after recovery.
                self.assertEqual(buffer.first()[0], rows[0][0])
            finally:
                buffer.connection.close()


class CapacityTest(unittest.TestCase):
    def test_measurement_reports_real_bytes_and_a_derived_window(self):
        result = measure(points=100, interval_seconds=60, batches=20)
        self.assertEqual(result["observations_written"], 10000)
        self.assertGreater(result["sqlite_file_bytes"], result["encoded_bytes"] * 0.9)
        self.assertEqual(result["window_observations"], 100 * 72 * 60)
        expected = result["window_observations"] * result["sqlite_file_bytes"] / result["observations_written"]
        self.assertAlmostEqual(result["required_bytes_72h"], expected, delta=2)


if __name__ == "__main__":
    unittest.main()
