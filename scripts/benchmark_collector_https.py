"""Measure the authenticated collector API on an isolated loopback TLS stack."""

import argparse
import json
import math
import socket
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from email.utils import parsedate_to_datetime
from http.client import HTTPSConnection
from pathlib import Path
from uuid import UUID, uuid4


class LoopbackHTTPSConnection(HTTPSConnection):
    """Dial the published IPv4 port and validate TLS for localhost."""

    def connect(self):
        raw = socket.create_connection(("127.0.0.1", self.port), timeout=self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


def request(context, port, collector, route, payload=None, *, include_date=False, version=1):
    collector_id, token = collector
    conn = LoopbackHTTPSConnection("localhost", port, context=context, timeout=30)
    try:
        conn.request(
            "GET" if payload is None else "POST",
            f"/api/v1/edge/v{version}/{collector_id}/{route}/",
            body=None if payload is None else json.dumps(payload),
            headers={"Authorization": f"Edge {token}", "Content-Type": "application/json"},
        )
        response = conn.getresponse()
        body = response.read(512_001)
        if response.status not in (200, 204) or len(body) > 512_000:
            raise ValueError(f"Unexpected HTTP response ({response.status})")
        if include_date:
            date = response.getheader("Date")
            if not date:
                raise ValueError("The TLS proxy did not return a server Date.")
            return parsedate_to_datetime(date), time.monotonic()
        return json.loads(body) if body else None
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collectors", type=Path, required=True, help="Disposable credential file")
    parser.add_argument("--certificate", type=Path, required=True)
    parser.add_argument("--port", type=int, default=58443)
    parser.add_argument("--workers", type=int, choices=range(1, 17), default=8)
    parser.add_argument("--devices", type=int, choices=(1, 50, 500), default=50)
    parser.add_argument("--sweeps", type=int, choices=range(1, 21), default=3)
    args = parser.parse_args()

    credentials = json.loads(args.collectors.read_text(encoding="utf-8-sig"))
    collectors = [(str(UUID(row["id"])), row["token"]) for row in credentials]
    if len(collectors) != args.devices or len({row[0] for row in collectors}) != args.devices:
        parser.error("Provide exactly one distinct synthetic collector per selected device.")
    context = ssl.create_default_context(cafile=str(args.certificate))

    def call(collector, route, payload=None):
        return request(context, args.port, collector, route, payload)

    def prepare(collector):
        config = call(collector, "configuration")
        if len(config["points"]) != 80:
            raise ValueError("Each collector must have exactly 80 commissioned points.")
        server_clock = request(
            context,
            args.port,
            collector,
            "acknowledgment",
            {"revision": config["revision"]},
            include_date=True,
        )
        return config, server_clock

    def submit(job):
        collector, payload = job
        started = time.perf_counter()
        try:
            result = call(collector, "batches", payload)
        except (OSError, ValueError) as exc:
            return time.perf_counter() - started, None, type(exc).__name__
        return time.perf_counter() - started, result, None

    def jobs_for(configs, clock):
        server_time, monotonic_at_ack = clock
        timestamp = (
            server_time + timedelta(seconds=time.monotonic() - monotonic_at_ack)
        ).isoformat()
        return [
            (
                collector,
                {
                    "batch_id": str(uuid4()),
                    "revision": config["revision"],
                    "observations": [
                        {
                            "point_id": point["id"],
                            "observed_at": timestamp,
                            "value": 1 if point["kind"] == "NUMERIC" else "on",
                            "quality": "GOOD",
                        }
                        for point in config["points"]
                    ],
                },
            )
            for collector, config in zip(collectors, configs, strict=True)
        ]

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        prepared = list(pool.map(prepare, collectors))
        configs, clocks = zip(*prepared, strict=True)
        clock = max(clocks, key=lambda value: value[1])
        # The HTTP Date header has second precision. Wait for a full second
        # after the last acknowledgment before timestamping any observations.
        time.sleep(1.1)
        failed = False
        for sweep in range(args.sweeps):
            jobs = jobs_for(configs, clock)
            started = time.perf_counter()
            results = list(pool.map(submit, jobs))
            duration = time.perf_counter() - started
            latencies = sorted(delay for delay, _, _ in results)
            inserted = sum(receipt["inserted"] for _, receipt, _ in results if receipt)
            successful = sum(
                receipt is not None
                and receipt["batch_id"] == payload["batch_id"]
                and (receipt["accepted"], receipt["inserted"], receipt["rejected"]) == (80, 80, 0)
                for (_, payload), (_, receipt, _) in zip(jobs, results, strict=True)
            )
            print(
                json.dumps(
                    {
                        "sweep": sweep + 1,
                        "observed_at": jobs[0][1]["observations"][0]["observed_at"],
                        "seconds": round(duration, 3),
                        "inserted": inserted,
                        "observations_per_second": round(inserted / duration, 2),
                        "successful_requests": successful,
                        "failed_requests": args.devices - successful,
                        "ack_ms": {
                            f"p{p}": round(
                                latencies[math.ceil(len(latencies) * p / 100) - 1] * 1000, 2
                            )
                            for p in (50, 95, 99)
                        },
                    }
                ),
                flush=True,
            )
            if successful != args.devices:
                failed = True
                break
            if sweep + 1 < args.sweeps:
                time.sleep(max(0, 30 - duration))
        if failed:
            return 1

        replay = list(pool.map(submit, jobs))
        matched = sum(
            duplicate == original and duplicate is not None
            for (_, original, _), (_, duplicate, _) in zip(results, replay, strict=True)
        )
        # Same observations under new batch IDs must report event deduplication.
        fresh_ids = [(collector, {**body, "batch_id": str(uuid4())}) for collector, body in jobs]
        duplicate_events = sum(
            receipt is not None
            and (receipt["inserted"], receipt["duplicates"], receipt["rejected"]) == (0, 80, 0)
            for _, receipt, _ in pool.map(submit, fresh_ids)
        )
        print(
            json.dumps(
                {"replay_receipts_matched": matched, "deduplicated_batches": duplicate_events}
            )
        )
        return int(matched != args.devices or duplicate_events != args.devices)


if __name__ == "__main__":
    raise SystemExit(main())
