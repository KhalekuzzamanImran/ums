import asyncio
import unittest

from ums_edge.collector import run
from ums_edge.runtime import Buffer, RetryLater


class RuntimeTest(unittest.IsolatedAsyncioTestCase):
    async def test_acknowledges_before_collecting_and_persists_batch(self):
        stop = asyncio.Event()
        buffer = Buffer(":memory:")
        calls = []

        class Client:
            async def configuration(self):
                return {"revision": 4, "interval_seconds": 30}

            async def acknowledge(self, config):
                calls.append(("ack", config["revision"]))

            async def flush_one(self, queue):
                calls.append(("flush", queue.first()))
                return False

        class Adapter:
            async def read(self, config):
                calls.append(("read", config["revision"]))
                stop.set()
                return [{"point_id": "synthetic", "value": 1.5}]

        try:
            await run(Client(), Adapter(), buffer, stop)
            self.assertEqual(calls, [("ack", 4), ("flush", None), ("read", 4)])
            self.assertIsNotNone(buffer.first())
        finally:
            buffer.connection.close()

    async def test_upload_backoff_does_not_prevent_offline_collection(self):
        stop = asyncio.Event()
        buffer = Buffer(":memory:")

        class Client:
            async def configuration(self):
                return {"revision": 4, "interval_seconds": 30}

            async def acknowledge(self, config):
                pass

            async def flush_one(self, queue):
                raise RetryLater(60)

        class Adapter:
            async def read(self, config):
                stop.set()
                return [{"point_id": "synthetic", "value": 1.5}]

        try:
            await asyncio.wait_for(run(Client(), Adapter(), buffer, stop), timeout=1)
            self.assertEqual(buffer.stats()["pending_batches"], 1)
        finally:
            buffer.connection.close()
