import tempfile
import unittest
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
