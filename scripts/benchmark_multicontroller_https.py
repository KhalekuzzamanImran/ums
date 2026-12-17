"""Bounded fixed-cadence HTTPS workload for commissioned v2 BACnet collectors."""

import argparse
import hashlib
import json
import math
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from benchmark_collector_https import request


def batches(configurations, timestamp):
    groups = []
    remaining = 500
    for config in configurations:
        points = config["points"]
        assignment = config["assignment_id"]
        for start, point in enumerate(points):
            if remaining == 0:
                yield {"batch_id": str(uuid4()), "groups": groups}
                groups, remaining = [], 500
            if start == 0 or not groups or groups[-1]["assignment_id"] != assignment:
                groups.append(
                    {"assignment_id": assignment, "revision": config["revision"], "observations": []}
                )
            groups[-1]["observations"].append(
                {
                    "point_id": point["id"],
                    "observed_at": timestamp,
                    "quality": "GOOD",
                    "value": 1 if point["kind"] == "NUMERIC" else "on",
                }
            )
            remaining -= 1
    if groups:
        yield {"batch_id": str(uuid4()), "groups": groups}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collectors", type=Path, required=True)
    parser.add_argument("--certificate", type=Path, required=True)
    parser.add_argument("--port", type=int, default=58443)
    parser.add_argument("--devices", type=int, choices=(1, 50, 500), required=True)
    parser.add_argument("--sweeps", type=int, choices=range(1, 21), default=3)
    args = parser.parse_args()
    collectors = json.loads(args.collectors.read_text(encoding="utf-8-sig"))
    assignments = [assignment for collector in collectors for assignment in collector["assignments"]]
    if len(set(assignments)) != len(assignments) or len(assignments) != args.devices:
        parser.error("The fixture must contain exactly one distinct assignment per device.")
    context = ssl.create_default_context(cafile=str(args.certificate))

    def call(collector, route, body=None, **options):
        return request(
            context, args.port, (collector["id"], collector["token"]), route, body,
            version=2, **options
        )

    def prepare(collector):
        configs = []
        clock = None
        for index, assignment in enumerate(collector["assignments"]):
            if index and index % 14 == 0:
                # Setup uses the ordinary authenticated control-plane request budget.
                time.sleep(61)
            root = f"assignments/{assignment}"
            config = call(collector, f"{root}/configuration")
            if config["assignment_id"] != assignment or len(config["points"]) != 80:
                raise ValueError("Unexpected assignment or point count.")
            content = {key: value for key, value in config.items() if key != "checksum"}
            canonical = json.dumps(content, sort_keys=True, separators=(",", ":")).encode("ascii")
            if hashlib.sha256(canonical).hexdigest() != config["checksum"]:
                raise ValueError("Assignment checksum mismatch.")
            clock = call(
                collector, f"{root}/acknowledgment",
                {"revision": config["revision"], "checksum": config["checksum"]},
                include_date=True,
            )
            configs.append(config)
        return configs, clock

    def send(collector, payloads):
        result = []
        for payload in payloads:
            started = time.monotonic()
            try:
                receipt = call(collector, "batches", payload)
                error = None
            except (ValueError, OSError) as exc:
                receipt, error = None, str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            result.append((payload, receipt, error, time.monotonic() - started))
        return result, time.monotonic()

    with ThreadPoolExecutor(max_workers=len(collectors)) as setup:
        configured = list(setup.map(prepare, collectors))
    clock, captured = max((entry[1] for entry in configured), key=lambda item: item[1])
    time.sleep(1.1)
    baseline = time.monotonic()
    scheduled = []
    with ThreadPoolExecutor(max_workers=len(collectors)) as pool:
        for index in range(args.sweeps):
            due = baseline + index * 30
            time.sleep(max(0, due - time.monotonic()))
            if len(scheduled) > 1 and any(not task.done() for task in scheduled[-2][1]):
                print(json.dumps({"backlog_limit": True, "scheduled_sweeps": len(scheduled)}))
                return 1
            stamp = (clock + timedelta(seconds=due - captured)).isoformat()
            tasks = [
                pool.submit(send, collector, list(batches(configs, stamp)))
                for collector, (configs, _) in zip(collectors, configured, strict=True)
            ]
            scheduled.append((due, tasks, stamp))

        all_passed = True
        missed = 0
        for index, (due, tasks, stamp) in enumerate(scheduled, start=1):
            results = [task.result() for task in tasks]
            duration = max(done for _, done in results) - due
            batches_sent = [row for rows, _ in results for row in rows]
            success = 0
            for payload, receipt, _, _ in batches_sent:
                count = sum(len(group["observations"]) for group in payload["groups"])
                if receipt and (
                    receipt["batch_id"], receipt["accepted"], receipt["inserted"], receipt["rejected"]
                ) == (payload["batch_id"], count, count, 0):
                    success += 1
            inserted = sum(receipt["inserted"] for _, receipt, _, _ in batches_sent if receipt)
            latencies = sorted(elapsed * 1000 for _, _, _, elapsed in batches_sent)
            errors = [error for _, _, error, _ in batches_sent if error]
            offered = sum(
                len(group["observations"])
                for payload, _, _, _ in batches_sent
                for group in payload["groups"]
            )
            missed += duration > 30
            print(json.dumps({
                "sweep": index, "observed_at": stamp, "seconds": round(duration, 3),
                "inserted": inserted, "observations_per_second": round(inserted / duration, 2),
                "successful_requests": success, "failed_requests": len(batches_sent) - success,
                "offered": offered,
                "offered_per_second": round(offered / 30, 2),
                "http_429": sum("(429)" in error for error in errors),
                "http_503": sum("(503)" in error for error in errors),
                "other_errors": sorted({e for e in errors if "(429)" not in e and "(503)" not in e}),
                "missed_intervals_so_far": missed,
                "ack_ms": {f"p{p}": round(latencies[math.ceil(len(latencies) * p / 100) - 1], 2)
                           for p in (50, 95, 99)},
            }), flush=True)
            all_passed &= success == len(batches_sent) and duration <= 30
        if success == len(batches_sent):
            # Separate replay load from the fixed-cadence workload and its rate window.
            time.sleep(61)
            replayed = 0
            deduplicated = 0
            futures = []
            for collector, (rows, _) in zip(collectors, results, strict=True):
                originals = [payload for payload, _, _, _ in rows]
                fresh = [{**payload, "batch_id": str(uuid4())} for payload in originals]
                futures.append(pool.submit(send, collector, originals + fresh))
            for (rows, _), future in zip(results, futures, strict=True):
                actual, _ = future.result()
                matched, fresh = actual[:len(rows)], actual[len(rows):]
                replayed += sum(
                    actual_receipt == expected_receipt
                    for (_, actual_receipt, _, _), (_, expected_receipt, _, _) in zip(matched, rows, strict=True)
                )
                deduplicated += sum(
                    receipt is not None
                    and receipt["batch_id"] == payload["batch_id"]
                    and receipt["duplicates"] == sum(len(group["observations"]) for group in payload["groups"])
                    and receipt["inserted"] == receipt["rejected"] == 0
                    for payload, receipt, _, _ in fresh
                )
            print(json.dumps({"matched_receipts": replayed, "duplicate_only_batches": deduplicated}))
            all_passed &= replayed == deduplicated == len(batches_sent)
    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
