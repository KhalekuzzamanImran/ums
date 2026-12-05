import asyncio
import unittest

from ums_edge.collector import run
from ums_edge.runtime import Buffer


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
