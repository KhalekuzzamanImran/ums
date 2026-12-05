"""Single-controller runtime using an injected read-only adapter."""

import asyncio
import logging
import random
from urllib.error import HTTPError, URLError

from .runtime import BufferFull, RetryLater

logger = logging.getLogger(__name__)


async def run(client, adapter, buffer, stop: asyncio.Event):
    configuration = await client.configuration()
    interval = configuration.get("interval_seconds")
    if type(interval) is not int or not 1 <= interval <= 86400:
        raise ValueError("Invalid collection interval.")
    await client.acknowledge(configuration)
    failures = 0
    while not stop.is_set():
        delay = interval
        try:
            # Send durable backlog in FIFO order before collecting a new batch.
            for _ in range(16):
                if stop.is_set() or not await client.flush_one(buffer):
                    break
            if stop.is_set():
                break
            observations = await adapter.read(configuration)
            for start in range(0, len(observations), 500):
                buffer.add(configuration["revision"], observations[start:start + 500])
            failures = 0
        except BufferFull:
            logger.warning("Collection buffer full. Pending batches retained.")
        except (RetryLater, URLError, TimeoutError) as exc:
            if isinstance(exc, HTTPError):
                raise
            failures = min(failures + 1, 8)
            minimum = exc.args[0] if isinstance(exc, RetryLater) else 0
            delay = max(minimum, min(300, 2 ** failures)) + random.uniform(0, 1)
            logger.warning("Collector transport delayed. Pending batches retained.")
        try:
            await asyncio.wait_for(stop.wait(), timeout=delay)
        except TimeoutError:
            pass
