"""Unit tests for the PERF-01 workload harness (no database, no network).

They cover the schedule, phase transitions, retry accounting and observation
reconciliation of ``scripts/benchmark_multicontroller_https.py``, the phase summaries of
``scripts/perf01_sampler.py``, and simulated runs against an in-process fake server that
enforces a quota and loses responses after committing.
"""

import json
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import benchmark_multicontroller_https as bench  # noqa: E402
import perf01_sampler as sampler  # noqa: E402


def config(assignment, points=80):
    return {
        "assignment_id": assignment,
        "revision": 1,
        "points": [{"id": f"{assignment}-p{i}", "kind": "NUMERIC"} for i in range(points)],
    }


# ----------------------------------------------------------------------- schedule


def test_fixed_schedule_keeps_the_existing_thirty_second_cadence():
    ticks = bench.schedule("fixed", 3)
    assert [(t.index, t.phase, t.offset) for t in ticks] == [
        (0, "normal", 0.0),
        (1, "normal", 30.0),
        (2, "normal", 60.0),
    ]


def test_overload_profile_matches_the_approved_workload():
    ticks = bench.schedule("overload", 60, overload_minutes=5, recovery_minutes=10)
    phases = [t.phase for t in ticks]
    assert phases.count("normal") == 60
    assert phases.count("overload") == 20
    assert phases.count("recovery") == 20
    offsets = [t.offset for t in ticks]
    assert offsets == sorted(offsets) and len(set(offsets)) == len(offsets)
    windows = bench.phase_windows(ticks)
    assert windows["normal"] == (0.0, 1800.0)
    assert windows["overload"] == (1800.0, 2100.0)
    assert windows["recovery"] == (2100.0, 2700.0)
    # 40,000 observations per tick: 1,333.33/s normal and 2,666.67/s overload.
    assert round(60 * 40_000 / 1800, 2) == 1333.33
    assert round(20 * 40_000 / 300, 2) == 2666.67
    assert 60 * 40_000 == 2_400_000


def test_schedule_rejects_unknown_profiles():
    with pytest.raises(ValueError):
        bench.schedule("soak", 3)


def test_command_line_stays_backward_compatible_and_allows_long_runs():
    parser = bench.build_parser()
    base = ["--collectors", "c.json", "--certificate", "ca.pem", "--devices", "500"]
    legacy = parser.parse_args([*base, "--sweeps", "20"])
    assert (legacy.profile, legacy.sweeps) == ("fixed", 20)
    assert parser.parse_args([*base, "--sweeps", "60"]).sweeps == 60
    assert parser.parse_args([*base, "--sweeps", "2880"]).sweeps == 2880  # 24 h, if approved
    with pytest.raises(SystemExit):
        parser.parse_args([*base, "--sweeps", "2881"])
    overload = parser.parse_args([*base, "--sweeps", "60", "--profile", "overload"])
    assert (overload.overload_minutes, overload.recovery_minutes) == (5.0, 10.0)


def test_one_hundred_devices_make_sixteen_distinct_batches_of_five_hundred():
    payloads = list(bench.batches([config(f"a{i}") for i in range(100)], "2026-12-20T00:00:00Z"))
    assert len(payloads) == 16
    assert {bench.observation_count(p) for p in payloads} == {500}
    assert len({p["batch_id"] for p in payloads}) == 16
    stamps = {o["observed_at"] for p in payloads for g in p["groups"] for o in g["observations"]}
    assert stamps == {"2026-12-20T00:00:00Z"}


# ----------------------------------------------------------------------- ledger


def batch(batch_id, tick=0, phase="normal", observations=500):
    return bench.Batch(batch_id, tick, phase, 0, observations, enqueued=0.0)


def receipt(batch_id, inserted=500, duplicates=0, rejected=0):
    return {
        "batch_id": batch_id,
        "accepted": inserted + duplicates + rejected,
        "inserted": inserted,
        "duplicates": duplicates,
        "rejected": rejected,
    }


def test_reconciliation_accounts_for_every_observation_once():
    ledger = bench.Ledger()
    for name in ("a", "b", "c", "d"):
        ledger.offer(batch(name))
    ledger.attempt("a", 429, 5)
    ledger.attempt("a", 200, 7)
    ledger.acknowledge("a", receipt("a"), 1.0)
    ledger.attempt("b", 200, 6)
    ledger.acknowledge("b", receipt("b", inserted=499, rejected=1), 1.0)
    ledger.attempt("c", 403, 3)
    ledger.refuse("c", "HTTP 403", 1.0)
    result = ledger.reconcile()
    assert result["offered_unique"] == 2000
    assert result["persisted"] == 999
    assert result["rejected_in_receipts"] == 1
    assert result["refused_batches_observations"] == 500
    assert result["pending"] == 500  # batch d was never acknowledged
    assert result["accounted"] == 2000 and result["reconciled"]
    assert result["retry_attempts"] == 1  # retries are attempts, not observations
    assert result["retried_observations"] == 500


def test_receipt_mismatch_breaks_reconciliation():
    ledger = bench.Ledger()
    ledger.offer(batch("a"))
    ledger.acknowledge("a", receipt("other"), 1.0)
    assert not ledger.reconcile()["reconciled"]


def test_a_batch_cannot_be_offered_twice_or_settled_twice():
    ledger = bench.Ledger()
    ledger.offer(batch("a"))
    with pytest.raises(ValueError):
        ledger.offer(batch("a"))
    ledger.acknowledge("a", receipt("a"), 1.0)
    ledger.refuse("a", "HTTP 500", 2.0)
    assert ledger.batches["a"].terminal is None and ledger.pending() == []


def test_evaluate_applies_existing_and_overload_criteria():
    clean = {
        "missed_intervals": 0,
        "http_429": 0,
        "http_503": 0,
        "admission_quota_429": 0,
        "refused_batches": 0,
        "unexpected": [],
        "drain_seconds": None,
    }
    reconciled = {
        "pending": 0,
        "rejected_in_receipts": 0,
        "refused_batches_observations": 0,
        "duplicates_in_receipts": 0,
        "reconciled": True,
    }
    replay = {"passed": True}
    assert bench.evaluate("fixed", {"normal": clean}, reconciled, replay) == []
    assert bench.evaluate("fixed", {"normal": {**clean, "http_429": 1}}, reconciled, replay)
    failures = bench.evaluate(
        "overload", {"normal": clean, "overload": clean, "recovery": clean}, reconciled, replay
    )
    assert "overload: admission quota backpressure was not demonstrated" in failures
    assert "recovery: backlog did not drain within the drain limit" in failures
    passing = bench.evaluate(
        "overload",
        {
            "normal": clean,
            "overload": {**clean, "http_429": 12, "admission_quota_429": 12},
            "recovery": {**clean, "drain_seconds": 180.0},
        },
        reconciled,
        replay,
    )
    assert passing == []
    assert bench.evaluate("fixed", {"normal": clean}, {**reconciled, "pending": 5}, replay)
    assert bench.evaluate(
        "fixed", {"normal": clean}, {**reconciled, "duplicates_in_receipts": 5}, replay
    )


# ----------------------------------------------------------------------- simulation


def envelope(status, detail):
    return json.dumps(
        {"error": {"status_code": status, "details": {"detail": detail}, "request_id": None}}
    ).encode()


THROTTLED = "Request was throttled. Expected available in {} seconds."
UNAVAILABLE = "Ingestion admission is temporarily unavailable. Expected available in 2 seconds."


class FakeServer:
    """Follows the real admission contract on a short window: fixed wall-clock windows
    counted per collector and tenant at admission time (retries included), a 429 envelope
    whose Retry-After points at the end of the window, idempotent receipts per batch id,
    duplicate detection per observation, and responses lost after commit for chosen
    batches. ``fault`` makes it answer as a failing proxy or failing admission store."""

    def __init__(self, quota=None, window=2, lose=(), stall=0.0, fault=None):
        self.lock = threading.Lock()
        self.receipts, self.seen, self.used = {}, set(), {}
        self.quota, self.window, self.lose, self.stall = quota, window, set(lose), stall
        self.fault = fault
        self.calls = 0
        self.limits = (10**6, quota or 10**9, 10**9)

    def answer(self, status, body, content_type="application/json", retry_after=None):
        shape = bench.describe_response(status, content_type, body)
        return status, retry_after, None, shape

    def deliver(self, collector, payload):
        if self.stall:
            time.sleep(self.stall)
        with self.lock:
            self.calls += 1
            if collector["token"] != "good":  # noqa: S105 - synthetic fake-server token
                return self.answer(403, envelope(403, "Invalid collector credential."))
            if self.fault == "proxy":
                html = b"<html><center><h1>503 Service Temporarily Unavailable</h1></center></html>"
                return self.answer(503, html, "text/html")
            if self.fault == "store":
                return self.answer(503, envelope(503, UNAVAILABLE), retry_after=2.0)
            batch_id = payload["batch_id"]
            count = bench.observation_count(payload)
            if self.quota is not None:
                seconds = int(time.time())
                key = (collector["id"], seconds // self.window)
                if self.used.get(key, 0) + count > self.quota:
                    wait = self.window - seconds % self.window
                    return self.answer(429, envelope(429, THROTTLED.format(wait)), retry_after=wait)
                self.used[key] = self.used.get(key, 0) + count
            if batch_id in self.receipts:
                return 200, None, self.receipts[batch_id], None
            observations = [
                (o["point_id"], o["observed_at"])
                for g in payload["groups"]
                for o in g["observations"]
            ]
            inserted = sum(1 for o in observations if o not in self.seen)
            self.seen.update(observations)
            result = receipt(batch_id, inserted=inserted, duplicates=count - inserted)
            self.receipts[batch_id] = result
            if batch_id in self.lose:
                self.lose.discard(batch_id)
                raise ConnectionResetError("response lost after commit")
            return 200, None, result, None


def simulate(server, ticks, collectors=2, strict=frozenset({"normal"}), drain=20.0):
    people = [{"id": f"c{i}", "token": "good"} for i in range(collectors)]
    configured = [[config(f"a{i}")] for i in range(collectors)]
    ledger = bench.Ledger()
    events = []
    outcome = bench.run_workload(
        ticks,
        people,
        configured,
        server.deliver,
        ledger,
        datetime(2026, 12, 20, tzinfo=UTC),
        time.monotonic(),
        strict_phases=strict,
        drain_limit=drain,
        emit=events.append,
    )
    bench.attribute(ledger.attempts, server.limits, window=server.window)
    return ledger, outcome, events


def compressed(profile_counts, step):
    ticks, offset = [], 0.0
    for phase, count, gap in profile_counts:
        for _ in range(count):
            ticks.append(bench.Tick(len(ticks), phase, offset))
            offset += gap * step
    return ticks


def test_overload_retries_with_stable_ids_and_reconciles_without_loss():
    server = FakeServer(quota=480, window=2)  # 240/s per collector: normal 160/s, overload 320/s
    # Some 2 s window always holds >= 8 ticks (640 observations; quota 480) at any alignment.
    ticks = compressed([("normal", 2, 2), ("overload", 16, 1), ("recovery", 3, 2)], step=0.25)
    ledger, outcome, events = simulate(server, ticks)
    result = ledger.reconcile()
    assert outcome["aborted"] is None and events == []
    assert result["pending"] == 0 and result["reconciled"]
    assert result["persisted"] == result["offered_unique"] == 21 * 2 * 80
    assert result["duplicates_in_receipts"] == 0
    assert result["retry_attempts"] > 0
    overload = bench.phase_report(ledger, ticks, "overload")
    assert overload["http_429"] > 0 and overload["unexpected"] == []
    assert overload["admission_quota_429"] == overload["http_429"]
    assert outcome["drain_seconds"] is not None


def test_a_response_lost_after_commit_is_retried_without_double_counting(monkeypatch):
    server = FakeServer()
    ticks = compressed([("normal", 3, 1)], step=0.2)
    original_offer = bench.Ledger.offer

    def offer_and_mark(ledger, entry):
        original_offer(ledger, entry)
        if entry.tick == 1 and entry.collector == 0:
            server.lose.add(entry.batch_id)

    monkeypatch.setattr(bench.Ledger, "offer", offer_and_mark)
    ledger, outcome, _ = simulate(server, ticks)
    result = ledger.reconcile()
    assert result["reconciled"] and result["pending"] == 0
    assert result["persisted"] == 3 * 2 * 80
    assert result["retry_attempts"] == 1
    unexpected = bench.phase_report(ledger, ticks, "normal")["unexpected"]
    assert unexpected == ["transport:ConnectionResetError"]


def test_a_backed_up_normal_sweep_aborts_with_backlog_limit():
    server = FakeServer(stall=0.6)
    ticks = compressed([("normal", 5, 1)], step=0.1)
    ledger, outcome, events = simulate(server, ticks, collectors=1, drain=1.0)
    assert outcome["aborted"] == {"backlog_limit": True, "scheduled_sweeps": 2}
    assert events == [outcome["aborted"]]
    assert ledger.reconcile()["pending"] > 0


def test_replay_returns_identical_receipts_and_fresh_ids_are_duplicates():
    server = FakeServer()
    ticks = compressed([("normal", 1, 1)], step=0.1)
    ledger, outcome, _ = simulate(server, ticks)
    originals = {b.batch_id: b.receipt for b in ledger.batches.values()}
    replay = bench.replay_check(server.deliver, outcome["last_payloads"], originals)
    assert replay["passed"] and replay["batches"] == 2
    assert replay["duplicate_submissions_observations"] == 160


def test_wrong_token_batch_is_refused():
    server = FakeServer()
    result = bench.unauthorized_check(
        server.deliver,
        {"id": "c0", "token": "good"},
        [config("a0")],
        datetime(2026, 12, 20, tzinfo=UTC),
        time.monotonic(),
    )
    assert result["refused"] and result["status"] == 403


# ----------------------------------------------------------------------- sampler


def sample(epoch, cpu, connections, wal):
    return {
        "t": epoch,
        "epoch": epoch,
        "containers": {"api": {"cpu_percent": cpu, "memory_mib": 300.0}},
        "workers": [{"pid": 8, "cpu_percent": cpu / 2, "rss_mib": 100.0}],
        "database": {
            "connections": connections,
            "active": 1,
            "lock_waits": 0,
            "wal_bytes": wal,
            "database_bytes": wal,
            "telemetry_index_bytes": wal // 4,
            "xact_commit": connections,
            "max_connections": 100,
        },
        "redis": {"used_memory_mib": 2.0, "ops_per_second": 50, "connected_clients": 4},
        "host": {"cpu_percent": cpu, "available_mib": 9000},
        "probes": {"me": {"status": 200, "ms": 10.0}, "sites": {"status": 200, "ms": 20.0}},
    }


def test_sampler_summarizes_each_phase_from_the_timeline():
    samples = [sample(e, cpu=10.0 * e, connections=e, wal=e * 1048576) for e in range(1, 11)]
    timeline = [
        {"phase": "normal", "start_epoch": 0, "end_epoch": 5.5},
        {"phase": "overload", "start_epoch": 5.5, "end_epoch": 8.5},
        {"phase": "recovery", "start_epoch": 8.5, "end_epoch": 20},
    ]
    phases = sampler.summarize_phases(samples, [], timeline)
    assert [p["phase"] for p in phases] == ["normal", "overload", "recovery"]
    assert phases[0]["summary"]["samples"] == 5
    assert phases[1]["summary"]["samples"] == 3
    assert phases[1]["summary"]["database"]["wal_generated_mib"] == 2.0
    assert phases[2]["summary"]["containers"]["api"]["cpu_percent"]["max"] == 100.0


def test_sampler_tolerates_failed_probes_and_errors():
    broken = {**sample(1, 5.0, 2, 0), "redis": {"error": "TimeoutExpired"}}
    broken["probes"] = {"me": {"status": 503, "ms": 900.0}, "sites": {"status": 200, "ms": 9.0}}
    summary = sampler.summarize([broken, sample(2, 6.0, 3, 1048576)], [{"state": "SUCCEEDED"}])
    assert summary["probe_failures"] == 1
    assert summary["redis"]["used_memory_mib_max"] == 2.0
    assert summary["reports_during_ingestion"] == [{"state": "SUCCEEDED"}]
