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
import shutil
import tempfile
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

from .runtime import Buffer

WINDOW_HOURS = 72


def _rows(identities, rng, at, start, size):
    return [
        {"point_id": identities[index % len(identities)], "observed_at": at,
         "quality": "GOOD", "value": round(rng.uniform(-1e4, 1e6), 4)}
        for index in range(start, start + size)
    ]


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
            rows = _rows(identities, rng, at, index * batch_size, batch_size)
            buffer.add_groups([{"assignment_id": assignment, "revision": 1, "observations": rows}])
        encoded = buffer.stats()["pending_bytes"]
        buffer.connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        buffer.connection.close()
        on_disk = path.stat().st_size
    observations = batches * batch_size
    per_observation = on_disk / observations
    per_window = points * math.ceil(WINDOW_HOURS * 3600 / interval_seconds)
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


def fill_window(*, points, interval_seconds, directory, storage_bytes):
    """Write and recover every observation from a 72-hour simulated schedule."""
    if points < 1 or not 1 <= interval_seconds <= WINDOW_HOURS * 3600:
        raise ValueError("Choose a positive workload that fits in the simulation window.")
    directory = Path(directory).resolve(strict=True)
    projection = measure(points=points, interval_seconds=interval_seconds, batches=16)
    reserve = 64 * 1024**2
    allowed = math.ceil(projection["required_bytes_72h"] * 1.15) + 8 * 1024**2
    if storage_bytes < allowed or shutil.disk_usage(directory).free < storage_bytes + reserve:
        raise ValueError(
            f"The measured workload needs a provisioned budget of at least "
            f"{math.ceil(allowed / 1024**2)} MiB and 64 MiB of additional free disk."
        )
    rng = random.Random(7)
    identities = [str(UUID(int=rng.getrandbits(128))) for _ in range(min(points, 100000))]
    assignment = str(uuid4())
    start = datetime.now(UTC) - timedelta(hours=WINDOW_HOURS)
    observations = batches = peak_wal = 0
    with tempfile.TemporaryDirectory(prefix="ums-buffer-", dir=directory) as temp:
        path = Path(temp) / "window.sqlite3"
        wal = Path(f"{path}-wal")
        buffer = Buffer(path, max_bytes=storage_bytes - 8 * 1024**2)
        with closing(buffer.connection):
            for step in range(0, WINDOW_HOURS * 3600, interval_seconds):
                at = (start + timedelta(seconds=step)).isoformat()
                for offset in range(0, points, 500):
                    size = min(500, points - offset)
                    rows = _rows(identities, rng, at, offset, size)
                    buffer.add_groups([{"assignment_id": assignment, "revision": 1, "observations": rows}])
                    observations += size
                    batches += 1
                    peak_wal = max(peak_wal, wal.stat().st_size)
                    if path.stat().st_size + wal.stat().st_size > storage_bytes:
                        raise ValueError("The measured SQLite and WAL storage exhausted the test budget.")
            stats = buffer.stats()
            buffer.connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        on_disk = path.stat().st_size
        reopened = Buffer(path, max_bytes=storage_bytes - 8 * 1024**2)
        with closing(reopened.connection):
            valid = reopened.connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            if not valid or reopened.stats()["pending_batches"] != batches:
                raise RuntimeError("The reopened buffer failed integrity or retention verification.")
            first_id, first_body = reopened.first()
            n = len(json.loads(first_body)["groups"][0]["observations"])
            reopened.confirm(first_id, first_body, {
                "batch_id": first_id, "accepted": n, "rejected": 0, "inserted": 0, "duplicates": n,
            })
            if reopened.stats()["pending_batches"] != batches - 1:
                raise RuntimeError("Replay did not remove exactly the confirmed batch.")
    return {
        "qualification": "accelerated_72h",
        "points": points, "interval_seconds": interval_seconds,
        "observations": observations, "batches": batches, "encoded_bytes": stats["pending_bytes"],
        "sqlite_file_bytes": on_disk, "peak_wal_bytes": peak_wal,
        "storage_budget_bytes": storage_bytes,
        "integrity": "ok", "receipt_confirmed_after_reopen": True,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--points", type=int, default=8000)
    parser.add_argument("--interval", type=int, default=30)
    parser.add_argument("--batches", type=int, default=200)
    parser.add_argument("--fill-window", type=Path, metavar="DISPOSABLE_DIRECTORY")
    parser.add_argument("--max-storage-mib", type=int)
    args = parser.parse_args(argv)
    if args.fill_window is not None:
        if not args.max_storage_mib or args.max_storage_mib < 1:
            parser.error("--fill-window requires an explicit positive --max-storage-mib budget")
        result = fill_window(
            points=args.points, interval_seconds=args.interval, directory=args.fill_window,
            storage_bytes=args.max_storage_mib * 1024**2,
        )
    else:
        result = measure(points=args.points, interval_seconds=args.interval, batches=args.batches)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
