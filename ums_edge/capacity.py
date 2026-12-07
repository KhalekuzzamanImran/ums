"""Measure durable-buffer storage per observation and size a 72-hour offline window.

The measurement writes representative v2 batches (UUID point identities, aware ISO-8601
timestamps, finite float values, GOOD quality, 500 observations per batch) through the
real ``Buffer`` into a SQLite file, checkpoints the WAL and reads the file size. The
72-hour requirement is extrapolated from the measured bytes per observation: it is a
calculation from a measurement, not a retention setting.

    python -m ums_edge.capacity --points 8000 --interval 30 --batches 200
"""

import argparse
import json
import math
import random
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from .runtime import Buffer

WINDOW_HOURS = 72


def measure(*, points, interval_seconds, batches, batch_size=500, seed=7):
    rng = random.Random(seed)
    identities = [str(uuid4()) for _ in range(min(points, 100000))]
    assignment = str(uuid4())
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "measure.sqlite3"
        buffer = Buffer(path, max_bytes=2**40)
        encoded = 0
        start = datetime.now(UTC) - timedelta(hours=1)
        for index in range(batches):
            at = (start + timedelta(seconds=index * interval_seconds)).isoformat()
            rows = [{"point_id": identities[(index * batch_size + offset) % len(identities)],
                     "observed_at": at, "quality": "GOOD", "value": round(rng.uniform(-1e4, 1e6), 4)}
                    for offset in range(batch_size)]
            buffer.add_groups([{"assignment_id": assignment, "revision": 1, "observations": rows}])
        encoded = buffer.stats()["pending_bytes"]
        buffer.connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        buffer.connection.close()
        on_disk = path.stat().st_size
    observations = batches * batch_size
    per_observation = on_disk / observations
    per_window = points * (WINDOW_HOURS * 3600 / interval_seconds)
    required = math.ceil(per_window * per_observation)
    return {
        "measured_at": datetime.now(UTC).isoformat(),
        "observations_written": observations,
        "encoded_bytes": encoded,
        "encoded_bytes_per_observation": round(encoded / observations, 2),
        "sqlite_file_bytes": on_disk,
        "sqlite_bytes_per_observation": round(per_observation, 2),
        "sqlite_overhead_ratio": round(on_disk / encoded, 4),
        "scenario": {"points": points, "interval_seconds": interval_seconds, "window_hours": WINDOW_HOURS},
        "window_observations": int(per_window),
        "required_bytes_72h": required,
        "required_gib_72h": round(required / 2**30, 2),
        "default_buffer_bytes": 128 * 2**20,
        "default_buffer_hours": round(128 * 2**20 / (per_observation * points * 3600 / interval_seconds), 2),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--points", type=int, default=8000)
    parser.add_argument("--interval", type=int, default=30)
    parser.add_argument("--batches", type=int, default=200)
    args = parser.parse_args(argv)
    print(json.dumps(measure(points=args.points, interval_seconds=args.interval, batches=args.batches), indent=2))


if __name__ == "__main__":
    main()
