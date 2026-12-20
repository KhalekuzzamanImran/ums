"""Fixed-cadence HTTPS workload for commissioned v2 BACnet collectors.

Profiles:

- ``fixed`` (default, backward compatible): ``--sweeps`` sweeps every 30 s at the
  reference rate. Every sweep must complete within its 30 s interval with no 429, 503
  or other error, and replay must return identical receipts.
- ``overload``: one continuous run against the same stack. Normal load for
  ``--sweeps`` sweeps, then ``--overload-minutes`` at twice the offered rate (every
  collector sends a distinct sweep every 15 s), then at least ``--recovery-minutes``
  of normal load, plus up to ``--drain-limit-minutes`` for the backlog to clear.

The client is synthetic. It keeps unacknowledged batches in memory and retries them
with the same batch identifier and observation timestamps, honouring Retry-After.
This load-tests server-side ingestion and admission. It does not exercise the
independent edge collector's durable on-disk buffer, which is qualified separately.

Every unique offered observation is reconciled as persisted, rejected, duplicate or
still pending. Retry attempts are counted separately and never as new observations.
"""

import argparse
import hashlib
import json
import math
import ssl
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from benchmark_collector_https import LoopbackHTTPSConnection, request

INTERVAL = 30.0  # collection interval in seconds; every tick's acknowledgment deadline
OVERLOAD_INTERVAL = 15.0  # two distinct sweeps per collection interval: twice the rate
BATCH_LIMIT = 500


def batches(configurations, timestamp):
    groups = []
    remaining = BATCH_LIMIT
    for config in configurations:
        points = config["points"]
        assignment = config["assignment_id"]
        for start, point in enumerate(points):
            if remaining == 0:
                yield {"batch_id": str(uuid4()), "groups": groups}
                groups, remaining = [], BATCH_LIMIT
            if start == 0 or not groups or groups[-1]["assignment_id"] != assignment:
                groups.append(
                    {
                        "assignment_id": assignment,
                        "revision": config["revision"],
                        "observations": [],
                    }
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


def observation_count(payload):
    return sum(len(group["observations"]) for group in payload["groups"])


# --------------------------------------------------------------------------- schedule


@dataclass(frozen=True)
class Tick:
    index: int
    phase: str
    offset: float  # seconds after the workload baseline


def schedule(profile, sweeps, overload_minutes=5.0, recovery_minutes=10.0):
    """Due offsets for every tick. Ticks never move: a late tick is missed, not delayed."""
    if profile == "fixed":
        return [Tick(i, "normal", i * INTERVAL) for i in range(sweeps)]
    if profile != "overload":
        raise ValueError(f"Unknown profile {profile!r}")
    ticks, offset = [], 0.0
    for phase, count, step in (
        ("normal", sweeps, INTERVAL),
        ("overload", round(overload_minutes * 60 / OVERLOAD_INTERVAL), OVERLOAD_INTERVAL),
        ("recovery", math.ceil(recovery_minutes * 60 / INTERVAL), INTERVAL),
    ):
        for _ in range(count):
            ticks.append(Tick(len(ticks), phase, offset))
            offset += step
    return ticks


def phase_windows(ticks):
    """Start offset and nominal end offset of each phase, in schedule order."""
    windows = {}
    for position, tick in enumerate(ticks):
        following = ticks[position + 1].offset if position + 1 < len(ticks) else None
        end = following if following is not None else tick.offset + INTERVAL
        start, _ = windows.get(tick.phase, (tick.offset, end))
        windows[tick.phase] = (start, end)
    return windows


# --------------------------------------------------------------------------- ledger


@dataclass
class Batch:
    batch_id: str
    tick: int
    phase: str
    collector: int
    observations: int
    enqueued: float
    attempts: int = 0
    receipt: dict | None = None
    terminal: str | None = None  # an explicit non-retryable refusal
    done: float | None = None


@dataclass
class Ledger:
    """Accounts for every offered batch and every attempt made to deliver it."""

    batches: dict = field(default_factory=dict)
    open: dict = field(default_factory=dict)  # unsettled batches only
    attempts: list = field(default_factory=list)  # (phase, tick, status, milliseconds)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def offer(self, batch):
        with self.lock:
            if batch.batch_id in self.batches:
                raise ValueError(f"Batch {batch.batch_id} offered twice.")
            self.batches[batch.batch_id] = batch
            self.open[batch.batch_id] = batch

    def attempt(self, batch_id, status, milliseconds):
        with self.lock:
            batch = self.batches[batch_id]
            batch.attempts += 1
            self.attempts.append((batch.phase, batch.tick, status, milliseconds))

    def acknowledge(self, batch_id, receipt, now):
        with self.lock:
            batch = self.batches[batch_id]
            if batch.done is None:
                batch.receipt, batch.done = receipt, now
                self.open.pop(batch_id, None)

    def refuse(self, batch_id, reason, now):
        with self.lock:
            batch = self.batches[batch_id]
            if batch.done is None:
                batch.terminal, batch.done = reason, now
                self.open.pop(batch_id, None)

    def pending(self):
        with self.lock:
            return list(self.open.values())

    def pending_observations(self):
        return sum(b.observations for b in self.pending())

    def reconcile(self):
        """Every unique offered observation: persisted, rejected, duplicate or pending."""
        with self.lock:
            values = list(self.batches.values())
        offered = sum(b.observations for b in values)
        receipts = [b for b in values if b.receipt is not None]
        persisted = sum(b.receipt.get("inserted", 0) for b in receipts)
        rejected = sum(b.receipt.get("rejected", 0) for b in receipts)
        duplicates = sum(b.receipt.get("duplicates", 0) for b in receipts)
        refused = sum(b.observations for b in values if b.terminal is not None)
        pending = sum(b.observations for b in values if b.done is None)
        mismatched = [
            b.batch_id
            for b in receipts
            if b.receipt.get("batch_id") != b.batch_id
            or b.receipt.get("accepted") != b.observations
            or b.receipt.get("inserted", 0) + b.receipt.get("duplicates", 0)
            + b.receipt.get("rejected", 0) != b.observations
        ]  # fmt: skip
        accounted = persisted + rejected + duplicates + refused + pending
        return {
            "offered_unique": offered,
            "persisted": persisted,
            "rejected_in_receipts": rejected,
            "duplicates_in_receipts": duplicates,
            "refused_batches_observations": refused,
            "pending": pending,
            "retried_observations": sum(b.observations for b in values if b.attempts > 1),
            "retry_attempts": sum(max(0, b.attempts - 1) for b in values),
            "receipt_mismatches": mismatched[:20],
            "accounted": accounted,
            "reconciled": accounted == offered and not mismatched,
        }


def percentiles(values):
    ordered = sorted(values)
    if not ordered:
        return None
    return {
        f"p{p}": round(ordered[max(0, math.ceil(len(ordered) * p / 100) - 1)], 2)
        for p in (50, 95, 99)
    }


def phase_report(ledger, ticks, phase, *, drain_seconds=None, max_backlog=0):
    members = [t for t in ticks if t.phase == phase]
    if not members:
        return None
    windows = phase_windows(ticks)
    start, end = windows[phase]
    indexes = {t.index for t in members}
    with ledger.lock:
        rows = [b for b in ledger.batches.values() if b.tick in indexes]
        attempts = [(a[0], a[2], a[3]) for a in ledger.attempts if a[0] == phase]
    offered = sum(b.observations for b in rows)
    accepted = sum(b.receipt.get("inserted", 0) for b in rows if b.receipt)
    duration = max(end - start, 1e-9)
    statuses = [status for _, status, _ in attempts]
    grouped = {}
    for batch in rows:
        grouped.setdefault(batch.tick, []).append(batch)
    missed = 0
    for tick in members:
        tick_rows = grouped.get(tick.index, [])
        finished = [b.done for b in tick_rows]
        missed += _missed(tick_rows, finished)
    return {
        "phase": phase,
        "ticks": len(members),
        "nominal_seconds": round(duration, 1),
        "offered": offered,
        "offered_per_second": round(offered / duration, 2),
        "accepted": accepted,
        "accepted_per_second": round(accepted / duration, 2),
        "attempts": len(attempts),
        "retried_batches": sum(1 for b in rows if b.attempts > 1),
        "http_429": statuses.count(429),
        "http_503": statuses.count(503),
        "unexpected": sorted({str(s) for s in statuses if s not in (200, 429, 503)}),
        "refused_batches": sum(1 for b in rows if b.terminal),
        "pending_observations": sum(b.observations for b in rows if b.done is None),
        "missed_intervals": missed,
        "max_backlog_observations": max_backlog,
        "drain_seconds": drain_seconds,
        "request_ms": percentiles([ms for _, s, ms in attempts if s == 200]),
        "ack_ms": percentiles(
            [(b.done - b.enqueued) * 1000 for b in rows if b.receipt and b.done is not None]
        ),
    }


def _missed(tick_rows, finished):
    """A tick is missed unless all its batches settled within one collection interval."""
    if not tick_rows or any(d is None for d in finished):
        return True
    return max(finished) - min(b.enqueued for b in tick_rows) > INTERVAL


def evaluate(profile, reports, reconciliation, replay):
    """Existing PERF-01 criteria, plus the overload phases' backpressure and recovery."""
    failures = []
    normal = reports.get("normal")
    if normal is None:
        failures.append("no normal phase")
    else:
        for key in ("missed_intervals", "http_429", "http_503", "refused_batches"):
            if normal[key]:
                failures.append(f"normal: {key}={normal[key]}")
        if normal["unexpected"]:
            failures.append(f"normal: unexpected={normal['unexpected']}")
    if profile == "overload":
        overload, recovery = reports.get("overload"), reports.get("recovery")
        if not overload or not (overload["http_429"] or overload["http_503"]):
            failures.append("overload: backpressure was not triggered")
        for name, report in (("overload", overload), ("recovery", recovery)):
            if report and (report["unexpected"] or report["refused_batches"]):
                failures.append(
                    f"{name}: unexpected={report['unexpected']} refused={report['refused_batches']}"
                )
        if not recovery or recovery["drain_seconds"] is None:
            failures.append("recovery: backlog did not drain within the drain limit")
    if reconciliation["pending"]:
        failures.append(f"pending observations={reconciliation['pending']}")
    if reconciliation["rejected_in_receipts"] or reconciliation["refused_batches_observations"]:
        failures.append("authorized observations were rejected")
    if reconciliation["duplicates_in_receipts"]:
        failures.append("distinct observations were counted as duplicates")
    if not reconciliation["reconciled"]:
        failures.append("reconciliation incomplete")
    if replay is not None and not replay.get("passed"):
        failures.append("replay check failed")
    return failures


# --------------------------------------------------------------------------- delivery


def post_batch(context, port, collector, payload, timeout=30):
    """One delivery attempt: (status, retry_after_seconds, receipt_or_None)."""
    connection = LoopbackHTTPSConnection("localhost", port, context=context, timeout=timeout)
    try:
        connection.request(
            "POST",
            f"/api/v1/edge/v2/{collector['id']}/batches/",
            body=json.dumps(payload),
            headers={"Authorization": f"Edge {collector['token']}",
                     "Content-Type": "application/json"},
        )  # fmt: skip
        response = connection.getresponse()
        body = response.read(512_001)
        retry_after = response.getheader("Retry-After")
        receipt = json.loads(body) if response.status == 200 and body else None
        return response.status, float(retry_after) if retry_after else None, receipt
    finally:
        connection.close()


class Sender(threading.Thread):
    """Delivers one collector's batches in order, retrying with the same batch id."""

    def __init__(self, index, collector, deliver, ledger, stop):
        super().__init__(daemon=True)
        self.index, self.collector, self.deliver = index, collector, deliver
        self.ledger, self.stop = ledger, stop
        self.queue, self.condition = deque(), threading.Condition()

    def put(self, batch, payload):
        with self.condition:
            self.queue.append((batch, payload))
            self.condition.notify()

    def backlog(self):
        with self.condition:
            return len(self.queue)

    def run(self):
        while not self.stop.is_set():
            with self.condition:
                while not self.queue and not self.stop.is_set():
                    self.condition.wait(0.5)
                if self.stop.is_set():
                    return
                batch, payload = self.queue[0]
            delay = self.attempt(batch, payload)
            if delay is None:
                with self.condition:
                    self.queue.popleft()
            else:
                self.stop.wait(delay)

    def attempt(self, batch, payload):
        """Return None when the batch is settled, otherwise seconds to wait before retrying."""
        started = time.monotonic()
        try:
            status, retry_after, receipt = self.deliver(self.collector, payload)
        except (OSError, ValueError) as exc:
            self.ledger.attempt(batch.batch_id, type(exc).__name__, _ms(started))
            return 2.0  # transport failure: the server may have committed; retry the same id
        self.ledger.attempt(batch.batch_id, status, _ms(started))
        if status == 200 and receipt is not None:
            self.ledger.acknowledge(batch.batch_id, receipt, time.monotonic())
            return None
        if status in (429, 503):
            return min(60.0, max(0.5, retry_after or 1.0))
        self.ledger.refuse(batch.batch_id, f"HTTP {status}", time.monotonic())
        return None


def _ms(started):
    return round((time.monotonic() - started) * 1000, 2)


# --------------------------------------------------------------------------- run


def run_workload(
    ticks, collectors, configured, deliver, ledger, clock, captured, *, strict_phases,
    drain_limit, emit, now=time.monotonic, sleep=time.sleep, on_start=None,
):  # fmt: skip
    """Enqueue every tick at its fixed due time and deliver until drained or aborted."""
    stop = threading.Event()
    senders = [
        Sender(i, collector, deliver, ledger, stop) for i, collector in enumerate(collectors)
    ]
    for sender in senders:
        sender.start()
    baseline = now()
    baseline_epoch = time.time()
    if on_start is not None:
        on_start(baseline_epoch)
    backlog_peak = {}
    overload_end = None
    drained_at = None
    aborted = None
    last_payloads = []
    try:
        for tick in ticks:
            due = baseline + tick.offset
            while now() < due:
                backlog = ledger.pending_observations()
                backlog_peak[tick.phase] = max(backlog_peak.get(tick.phase, 0), backlog)
                if overload_end is not None and drained_at is None and _drained(ledger, tick):
                    drained_at = now()
                sleep(min(0.5, max(0.0, due - now())))
            if tick.phase in strict_phases and _behind(ledger, tick.index - 2):
                aborted = {"backlog_limit": True, "scheduled_sweeps": tick.index}
                emit(aborted)
                break
            if tick.phase != "overload" and overload_end is None and tick.index > 0:
                previous = ticks[tick.index - 1]
                if previous.phase == "overload":
                    overload_end = now()
            stamp = (clock + timedelta(seconds=due - captured)).isoformat()
            last_payloads = []
            for index, (collector, configs) in enumerate(zip(collectors, configured, strict=True)):
                for payload in batches(configs, stamp):
                    batch = Batch(
                        payload["batch_id"], tick.index, tick.phase, index,
                        observation_count(payload), due,
                    )  # fmt: skip
                    ledger.offer(batch)
                    senders[index].put(batch, payload)
                    last_payloads.append((collector, payload))
        if aborted is None:
            deadline = now() + drain_limit
            final = ticks[-1]
            while ledger.pending() and now() < deadline:
                if overload_end is not None and drained_at is None and _drained(ledger, final):
                    drained_at = now()
                sleep(0.5)
            if overload_end is not None and drained_at is None and not ledger.pending():
                drained_at = now()
    finally:
        stop.set()
        for sender in senders:
            sender.join(timeout=35)
    drain_seconds = None
    if overload_end is not None and drained_at is not None:
        drain_seconds = round(max(0.0, drained_at - overload_end), 1)
    return {
        "aborted": aborted,
        "backlog_peak": backlog_peak,
        "drain_seconds": drain_seconds,
        "last_payloads": last_payloads,
        "elapsed": now() - baseline,
        "baseline_epoch": baseline_epoch,
    }


def _behind(ledger, tick_index):
    """True while a batch from ``tick_index`` or earlier is unsettled."""
    return tick_index >= 0 and any(b.tick <= tick_index for b in ledger.pending())


def _drained(ledger, current):
    """Backlog cleared: every batch enqueued before ``current`` is settled."""
    return not any(b.tick < current.index for b in ledger.pending())


def replay_check(deliver, last_payloads, originals):
    """Replay the final tick's batches (identical receipts) and fresh-id copies (all duplicates)."""
    matched = duplicate_only = 0
    for collector, payload in last_payloads:
        fresh = {**payload, "batch_id": str(uuid4())}
        for candidate, check in ((payload, "replay"), (fresh, "fresh")):
            receipt = _deliver_until_settled(deliver, collector, candidate)
            if check == "replay":
                matched += receipt is not None and receipt == originals.get(payload["batch_id"])
            else:
                duplicate_only += (
                    receipt is not None
                    and receipt["duplicates"] == observation_count(fresh)
                    and receipt["inserted"] == receipt["rejected"] == 0
                )
    count = len(last_payloads)
    return {
        "batches": count,
        "matched_receipts": matched,
        "duplicate_only_batches": duplicate_only,
        "duplicate_submissions_observations": sum(observation_count(p) for _, p in last_payloads),
        "passed": count > 0 and matched == duplicate_only == count,
    }


def _deliver_until_settled(deliver, collector, payload, attempts=20):
    for _ in range(attempts):
        try:
            status, retry_after, receipt = deliver(collector, payload)
        except (OSError, ValueError):
            time.sleep(2)
            continue
        if status == 200:
            return receipt
        if status not in (429, 503):
            return None
        time.sleep(min(60.0, max(0.5, retry_after or 1.0)))
    return None


def unauthorized_check(deliver, collector, configs, clock, captured):
    """A distinct batch with a wrong token must be refused; its id is checked as unpersisted."""
    stamp = (clock + timedelta(seconds=time.monotonic() - captured)).isoformat()
    payload = next(batches(configs, stamp))
    wrong = {**collector, "token": hashlib.sha256(collector["token"].encode()).hexdigest()}
    try:
        status, _, _ = deliver(wrong, payload)
    except (OSError, ValueError) as exc:
        status = type(exc).__name__
    return {"batch_id": payload["batch_id"], "status": status, "refused": status in (401, 403)}


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collectors", type=Path, required=True)
    parser.add_argument("--certificate", type=Path, required=True)
    parser.add_argument("--port", type=int, default=58443)
    parser.add_argument("--devices", type=int, choices=(1, 50, 500), required=True)
    parser.add_argument(
        "--sweeps", type=int, choices=range(1, 2881), default=3, metavar="1..2880",
        help="Fixed profile: number of 30 s sweeps. Overload profile: normal-phase sweeps.",
    )  # fmt: skip
    parser.add_argument("--profile", choices=("fixed", "overload"), default="fixed")
    parser.add_argument("--overload-minutes", type=float, default=5.0)
    parser.add_argument("--recovery-minutes", type=float, default=10.0)
    parser.add_argument(
        "--drain-limit-minutes", type=float, default=None,
        help="Bound on waiting for the backlog after the last tick "
        "(default 10 for overload, 1 for fixed).",
    )  # fmt: skip
    parser.add_argument("--timeline", type=Path, help="Write phase wall-clock windows here.")
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    if args.profile == "overload" and not (
        1 <= args.overload_minutes <= 60 and args.recovery_minutes >= 10
    ):
        parser.error("Overload needs 1-60 overload minutes and at least 10 recovery minutes.")
    drain_limit = 60 * (
        args.drain_limit_minutes
        if args.drain_limit_minutes is not None
        else (10 if args.profile == "overload" else 1)
    )
    collectors = json.loads(args.collectors.read_text(encoding="utf-8-sig"))
    assignments = [a for collector in collectors for a in collector["assignments"]]
    if len(set(assignments)) != len(assignments) or len(assignments) != args.devices:
        parser.error("The fixture must contain exactly one distinct assignment per device.")
    context = ssl.create_default_context(cafile=str(args.certificate))

    def call(collector, route, body=None, **options):
        return request(
            context, args.port, (collector["id"], collector["token"]), route, body,
            version=2, **options
        )  # fmt: skip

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
            )  # fmt: skip
            configs.append(config)
        return configs, clock

    def deliver(collector, payload):
        return post_batch(context, args.port, collector, payload)

    threads = []
    configured = [None] * len(collectors)

    def setup(position, collector):
        configured[position] = prepare(collector)

    for position, collector in enumerate(collectors):
        thread = threading.Thread(target=setup, args=(position, collector))
        thread.start()
        threads.append(thread)
    for thread in threads:
        thread.join()
    if any(entry is None for entry in configured):
        raise SystemExit("Collector setup failed.")
    clock, captured = max((entry[1] for entry in configured), key=lambda item: item[1])
    configs = [entry[0] for entry in configured]
    time.sleep(1.1)

    ticks = schedule(args.profile, args.sweeps, args.overload_minutes, args.recovery_minutes)
    ledger = Ledger()

    def write_timeline(baseline_epoch):
        # Written when load starts, so the sampler can time reports inside each phase.
        if args.timeline:
            staging = args.timeline.with_suffix(".tmp")
            staging.write_text(json.dumps([
                {"phase": phase, "start_epoch": baseline_epoch + start,
                 "end_epoch": baseline_epoch + end}
                for phase, (start, end) in phase_windows(ticks).items()
            ]))  # fmt: skip
            staging.replace(args.timeline)

    def emit(document):
        print(json.dumps(document), flush=True)

    outcome = run_workload(
        ticks, collectors, configs, deliver, ledger, clock, captured,
        strict_phases={"normal"}, drain_limit=drain_limit, emit=emit, on_start=write_timeline,
    )  # fmt: skip

    by_tick, statuses_by_tick = {}, {}
    for batch in ledger.batches.values():
        by_tick.setdefault(batch.tick, []).append(batch)
    for _, tick_index, status, _ in ledger.attempts:
        statuses_by_tick.setdefault(tick_index, []).append(status)
    missed = 0
    for tick in ticks:
        rows = by_tick.get(tick.index, [])
        if not rows:
            continue
        done = [b.done for b in rows]
        seconds = (max(done) - rows[0].enqueued) if all(d is not None for d in done) else None
        missed += seconds is None or seconds > INTERVAL
        inserted = sum(b.receipt["inserted"] for b in rows if b.receipt)
        latencies = sorted((b.done - b.enqueued) * 1000 for b in rows if b.done is not None)
        statuses = statuses_by_tick.get(tick.index, [])
        emit({
            "sweep": tick.index + 1,
            "phase": tick.phase,
            "observed_at": (clock + timedelta(seconds=rows[0].enqueued - captured)).isoformat(),
            "seconds": round(seconds, 3) if seconds is not None else None,
            "inserted": inserted,
            "observations_per_second": round(inserted / seconds, 2) if seconds else None,
            "offered": sum(b.observations for b in rows),
            "offered_per_second": round(sum(b.observations for b in rows) / INTERVAL, 2),
            "successful_requests": sum(1 for b in rows if b.receipt),
            "failed_requests": sum(1 for b in rows if b.receipt is None),
            "http_429": statuses.count(429),
            "http_503": statuses.count(503),
            "other_errors": sorted({str(s) for s in statuses if s not in (200, 429, 503)}),
            "missed_intervals_so_far": missed,
            "ack_ms": percentiles(latencies),
        })  # fmt: skip

    reports = {}
    for phase in ("normal", "overload", "recovery"):
        report = phase_report(
            ledger, ticks, phase,
            drain_seconds=outcome["drain_seconds"] if phase == "recovery" else None,
            max_backlog=outcome["backlog_peak"].get(phase, 0),
        )  # fmt: skip
        if report:
            reports[phase] = report
            emit({"phase_summary": report})

    replay = None
    if outcome["aborted"] is None and not ledger.pending():
        # Separate replay load from the fixed-cadence workload and its rate window.
        time.sleep(61)
        originals = {b.batch_id: b.receipt for b in ledger.batches.values() if b.receipt}
        replay = replay_check(deliver, outcome["last_payloads"], originals)
        emit(replay)
    unauthorized = unauthorized_check(deliver, collectors[0], configs[0], clock, captured)
    emit({"unauthorized": unauthorized})
    reconciliation = ledger.reconcile()
    failures = evaluate(args.profile, reports, reconciliation, replay)
    if outcome["aborted"]:
        failures.append("backlog_limit: a normal-load sweep was still unsettled two sweeps later")
    if not unauthorized["refused"]:
        failures.append(f"wrong-token batch was not refused: {unauthorized['status']}")
    emit({
        "profile": args.profile,
        "reconciliation": reconciliation,
        "unauthorized_batch_id": unauthorized["batch_id"],
        "failures": failures,
        "passed": not failures,
    })  # fmt: skip
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
