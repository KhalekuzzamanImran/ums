import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from ums_edge.runtime import Buffer, BufferFull


class BufferTest(unittest.TestCase):
    def test_reopen_and_confirm_only_complete_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queue.sqlite3"
            buffer = Buffer(path)
            identity = buffer.add(1, [{"point_id": "synthetic", "value": 42}])
            buffer.connection.close()
            buffer = Buffer(path)
            batch, body = buffer.first()
            self.assertEqual(batch, identity)
            with self.assertRaises(ValueError):
                buffer.confirm(batch, body, {"batch_id": batch})
            self.assertEqual(buffer.first()[0], batch)
            buffer.confirm(batch, body, dict(batch_id=batch, accepted=1, rejected=0, inserted=0, duplicates=1))
            self.assertIsNone(buffer.first())
            buffer.connection.close()

    def test_full_buffer_preserves_pending_batches(self):
        buffer = Buffer(":memory:", max_bytes=160)
        identity = buffer.add(1, [{"value": 42}])
        with self.assertRaises(BufferFull):
            buffer.add(1, [{"value": "x" * 160}])
        self.assertEqual(buffer.first()[0], identity)
        buffer.connection.close()

    def test_existing_database_and_quarantine_consume_one_capacity_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queue.sqlite3"
            with closing(sqlite3.connect(path)) as old, old:
                old.execute("CREATE TABLE pending (id TEXT PRIMARY KEY, body BLOB NOT NULL)")
                old.execute("INSERT INTO pending VALUES (?, ?)", ("legacy", b"data"))
            buffer = Buffer(path, max_bytes=100)
            try:
                self.assertEqual(buffer.stats()["pending_bytes"], 4)
                buffer.quarantine("legacy", b"unmatched", 422, "wrong body")
                self.assertEqual(buffer.stats()["pending_bytes"], 4)
                buffer.quarantine("legacy", b"data", 422, "rejected")
                buffer.quarantine("legacy", b"data", 422, "duplicate")
                stats = buffer.stats()
                self.assertEqual(stats["pending_bytes"], 0)
                self.assertEqual(stats["quarantined_batches"], 1)
                self.assertEqual(stats["quarantined_bytes"], 4)
                self.assertEqual(stats["remaining_bytes"], 96)
            finally:
                buffer.connection.close()
