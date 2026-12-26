"""Backpressure attribution and infrastructure-failure detection for PERF-01 (no database).

Infrastructure failures must never satisfy the overload acceptance criterion: only 429s
attributable to the admission quota count, and container, worker, database, Redis or
proxy failures (or missing evidence) fail the run.
"""

import json
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import benchmark_multicontroller_https as bench  # noqa: E402
import perf01_infrastructure as infra  # noqa: E402
from tests.test_perf01_harness import (  # noqa: E402
    THROTTLED,
    UNAVAILABLE,
    FakeServer,
    compressed,
    envelope,
    simulate,
)

JSON = "application/json"
WINDOW_START = 1_800_000_000 - 1_800_000_000 % 60  # an exact minute boundary


def attempt(status, t0, *, collector=0, observations=500, retry_after=None, shape=None,
            receipt=False, duration=0.05, phase="overload"):  # fmt: skip
    return {
        "batch_id": f"b{t0}-{collector}-{status}", "phase": phase, "tick": 0,
        "collector": collector, "observations": observations, "status": status,
        "t0": t0, "t1": t0 + duration, "ms": duration * 1000, "retry_after": retry_after,
        "shape": shape, "receipt": receipt,
    }  # fmt: skip


def throttled(wait):
    return bench.describe_response(429, JSON, envelope(429, THROTTLED.format(wait)))


def accepted_run(count, start, collector=0, spacing=0.5):
    return [
        attempt(
            200,
            start + i * spacing,
            collector=collector,
            receipt=True,
            shape=None,
            phase="overload",
        )  # fmt: skip
        for i in range(count)
    ]


def classify(attempts, limits=bench.REFERENCE_LIMITS, **options):
    bench.attribute(attempts, limits, **options)
    return attempts[-1]["class"]


# ----------------------------------------------------------------------- 429


def test_admission_quota_429_is_attributed():
    # 48 accepted batches of 500 = 24,000 (the collector limit) earlier in the same minute.
    history = accepted_run(48, WINDOW_START + 1)
    t0 = WINDOW_START + 40.2
    assert classify([*history, attempt(429, t0, retry_after=20, shape=throttled(20))]) == (
        "admission_quota"
    )


def test_tenant_quota_429_is_attributed_across_collectors():
    # Collectors 1-4 reach a 60,000 tenant limit; collector 0 is far below its own limit.
    history = [a for c in range(1, 5) for a in accepted_run(30, WINDOW_START + 1 + c * 0.1, c)]
    history += accepted_run(2, WINDOW_START + 2, 0)
    refused = attempt(429, WINDOW_START + 30.0, retry_after=30, shape=throttled(30))
    assert classify([*history, refused], limits=(60, 24_000, 60_000)) == "admission_quota"
    refused = attempt(429, WINDOW_START + 30.0, retry_after=30, shape=throttled(30))
    assert classify([*history, refused], limits=(60, 24_000, 120_000)) == ("throttle_unattributed")


def test_429_below_the_quota_is_not_attributed_to_admission():
    # The anonymous-source throttle answers with the same body; the volume proves otherwise.
    history = accepted_run(10, WINDOW_START + 1)
    t0 = WINDOW_START + 12.0
    assert classify([*history, attempt(429, t0, retry_after=48, shape=throttled(48))]) == (
        "throttle_unattributed"
    )


def test_429_whose_retry_after_misses_the_window_end_is_not_attributed():
    history = accepted_run(48, WINDOW_START + 1)
    t0 = WINDOW_START + 40.2
    assert classify([*history, attempt(429, t0, retry_after=7, shape=throttled(7))]) == (
        "throttle_unattributed"
    )


def test_concurrency_429_needs_an_abandoned_attempt_within_the_lease():
    abandoned = attempt("TimeoutError", WINDOW_START + 5, duration=30.0)
    t0 = WINDOW_START + 36.3
    refused = attempt(429, t0, retry_after=1, shape=throttled(1))
    assert classify([abandoned, refused]) == "admission_concurrency"
    lone = attempt(429, t0, retry_after=1, shape=throttled(1))
    assert classify([lone]) == "throttle_unattributed"


def test_malformed_429_and_missing_response_evidence_are_unexpected():
    html = bench.describe_response(429, "text/html", b"<html>Too Many Requests</html>")
    assert classify([attempt(429, WINDOW_START + 59.5, retry_after=1, shape=html)]) == (
        "malformed_429"
    )
    assert classify([attempt(429, WINDOW_START + 59.5, retry_after=1, shape=None)]) == (
        "unattributed_429:missing_response_evidence"
    )


# ----------------------------------------------------------------------- 503


def test_admission_503_counts_only_in_an_explicitly_expected_scenario():
    shape = bench.describe_response(503, JSON, envelope(503, UNAVAILABLE))
    expected = [attempt(503, WINDOW_START + 3, retry_after=2, shape=shape)]
    assert classify(expected, unavailable_expected=True) == "admission_unavailable_expected"
    unapproved = [attempt(503, WINDOW_START + 3, retry_after=2, shape=shape)]
    # Redis, database (OperationalError) and lease failures all produce this response.
    assert classify(unapproved) == "admission_unavailable_unapproved"
    assert "admission_unavailable_unapproved" not in bench.EXPECTED_CLASSES


@pytest.mark.parametrize(
    ("content_type", "body", "retry_after"),
    [
        ("text/html", b"<html><h1>503 Service Temporarily Unavailable</h1>nginx</html>", None),
        (JSON, b"{not json", 2),
        (JSON, envelope(502, UNAVAILABLE), 2),  # envelope status disagrees with HTTP status
        (JSON, json.dumps({"detail": "Service unavailable"}).encode(), 2),  # no envelope
        (JSON, envelope(503, "Upstream database unavailable."), 2),  # not admission
        (JSON, envelope(503, UNAVAILABLE), None),  # admission text without its Retry-After
    ],
)
def test_proxy_unknown_and_malformed_503_are_unexpected(content_type, body, retry_after):
    shape = bench.describe_response(503, content_type, body)
    result = classify([attempt(503, WINDOW_START + 3, retry_after=retry_after, shape=shape)],
                      unavailable_expected=True)  # fmt: skip
    assert result == "proxy_or_unknown_503"


def test_response_description_holds_no_body_content():
    body = envelope(503, UNAVAILABLE + " token=abc123secret")
    shape = bench.describe_response(503, "application/json; charset=utf-8", body)
    assert set(shape) == {"content_type", "bytes", "envelope", "detail"}
    assert "abc123secret" not in json.dumps(shape)
    assert shape == {"content_type": JSON, "bytes": len(body), "envelope": True,
                     "detail": "admission_unavailable"}  # fmt: skip


# ----------------------------------------------------------------------- criteria


def report(**overrides):
    base = {
        "missed_intervals": 0, "http_429": 0, "http_503": 0, "admission_quota_429": 0,
        "refused_batches": 0, "unexpected": [], "drain_seconds": 30.0,
    }  # fmt: skip
    return {**base, **overrides}


RECONCILED = {
    "pending": 0, "rejected_in_receipts": 0, "refused_batches_observations": 0,
    "duplicates_in_receipts": 0, "reconciled": True,
}  # fmt: skip


@pytest.mark.parametrize(
    "overload",
    [
        report(http_503=40, unexpected=["proxy_or_unknown_503"]),
        report(http_503=40, unexpected=["admission_unavailable_unapproved"]),
        report(http_429=9, unexpected=["throttle_unattributed"]),
        report(unexpected=["transport:ConnectionRefusedError"]),
    ],
)
def test_infrastructure_responses_cannot_satisfy_the_overload_criterion(overload):
    failures = bench.evaluate(
        "overload",
        {"normal": report(drain_seconds=None), "overload": overload, "recovery": report()},
        RECONCILED,
        {"passed": True},
    )
    assert "overload: admission quota backpressure was not demonstrated" in failures
    assert any(f.startswith("overload: unexpected=") for f in failures)


def test_quota_429_with_any_unexpected_response_still_fails():
    failures = bench.evaluate(
        "overload",
        {
            "normal": report(drain_seconds=None),
            "overload": report(
                http_429=5, admission_quota_429=5, unexpected=["proxy_or_unknown_503"]
            ),  # fmt: skip
            "recovery": report(),
        },
        RECONCILED,
        {"passed": True},
    )
    assert failures == ["overload: unexpected=['proxy_or_unknown_503'] refused=0"]


# ----------------------------------------------------------------------- simulations


class FlakyProxy(FakeServer):
    """Answers as a failing proxy for the first calls, then recovers."""

    def __init__(self, failures, **options):
        super().__init__(**options)
        self.failures = failures

    def deliver(self, collector, payload):
        with self.lock:
            failing = self.failures > 0
            self.failures -= failing
        if failing:
            html = b"<html><h1>503 Service Temporarily Unavailable</h1></html>"
            return self.answer(503, html, "text/html")
        return super().deliver(collector, payload)


def test_proxy_failures_are_retried_reconciled_and_still_fail_the_run():
    server = FlakyProxy(6)
    ticks = compressed([("normal", 1, 1), ("overload", 3, 1), ("recovery", 1, 1)], step=0.3)
    ledger, outcome, _ = simulate(server, ticks)
    result = ledger.reconcile()
    assert result["reconciled"] and result["pending"] == 0  # no loss, same batch ids
    reports = {
        phase: bench.phase_report(
            ledger, ticks, phase, drain_seconds=outcome["drain_seconds"] or 0.0
        )
        for phase in ("normal", "overload", "recovery")
    }
    failures = bench.evaluate("overload", reports, result, {"passed": True})
    assert "overload: admission quota backpressure was not demonstrated" in failures
    assert any("proxy_or_unknown_503" in f for f in failures)


def test_legitimate_backpressure_retries_and_reconciles_exactly():
    server = FakeServer(quota=480, window=2)
    ticks = compressed([("normal", 2, 2), ("overload", 16, 1), ("recovery", 3, 2)], step=0.25)
    ledger, outcome, _ = simulate(server, ticks)
    result = ledger.reconcile()
    assert result["reconciled"] and result["pending"] == 0
    assert result["persisted"] == result["offered_unique"] and result["duplicates_in_receipts"] == 0
    refused = [a for a in ledger.attempts if a["status"] == 429]
    assert refused and {a["class"] for a in refused} == {"admission_quota"}
    retried = {a["batch_id"] for a in refused}
    settled = {b.batch_id for b in ledger.batches.values() if b.receipt}
    assert retried <= settled  # every refused batch was later accepted under the same id
    overload = bench.phase_report(ledger, ticks, "overload")
    assert overload["admission_quota_429"] > 0 and overload["unexpected"] == []


def test_store_failure_503_under_overload_is_unapproved():
    server = FakeServer(fault="store")
    ticks = compressed([("overload", 1, 1)], step=0.1)
    ledger, _, _ = simulate(server, ticks, drain=0.6)
    classes = {a["class"] for a in ledger.attempts}
    assert classes == {"admission_unavailable_unapproved"}


# ----------------------------------------------------------------------- infrastructure


def container(service, cid, *, restarts=0, status="running", oom=False, health="healthy",
              started="2026-12-20T10:00:00Z", exit_code=0):  # fmt: skip
    return {
        "Id": cid, "Name": f"/common-ums-production-qual-{service}-1", "RestartCount": restarts,
        "Config": {"Labels": {"com.docker.compose.service": service,
                              "com.docker.compose.project": "common-ums-production-qual"}},
        "State": {"Status": status, "OOMKilled": oom, "ExitCode": exit_code,
                  "StartedAt": started, "Health": {"Status": health} if health else None},
    }  # fmt: skip


STACK = [("db", "c1"), ("redis", "c2"), ("api", "c3"), ("proxy", "c4"), ("telemetry-worker", "c5")]


def stack(**changes):
    items = []
    for service, cid in STACK:
        items.append(container(service, cid, **changes.get(service, {})))
    items.append(container("migrate", "c9", status="exited", health=None))
    return items


def event(action, service, **attributes):
    return json.dumps({
        "status": action, "id": "x", "Type": "container", "Action": action,
        "Actor": {"ID": "x", "Attributes": {"com.docker.compose.service": service,
                                            "name": f"qual-{service}-1", **attributes}},
        "time": 1_800_000_000,
    })  # fmt: skip


def canary(name):
    return event("die", "", name=name, exitCode="0", **{infra.CANARY_LABEL: infra.CANARY_VALUE})


def samples(pid_sets):
    return [json.dumps({"workers": [{"pid": p} for p in pids]}) for pids in pid_sets]


def evidence(**overrides):
    base = {
        "before": stack(),
        "after": stack(),
        "events": [event("start", "", name="canary-start", **{infra.CANARY_LABEL:
                                                              infra.CANARY_VALUE}),
                   canary("canary-start"), canary("canary-end")],
        "events_alive": True,
        "logs": {
            "api": '10.0.0.5 - - "POST /api/v1/edge/v2/x/batches/ HTTP/1.0" 429 120',
            "db": "LOG:  checkpoint complete: wrote 812 buffers",
            "redis": "1:M Background saving started",
            "proxy": '172.18.0.1 - - "POST /api/v1/edge/v2/x/batches/ HTTP/1.1" 503 96',
        },
        "samples": samples([(8, 9, 10, 11)] * 20),
        "ready_status": 200,
    }  # fmt: skip
    return {**base, **overrides}


def test_healthy_window_passes():
    result = infra.analyze(evidence(), expected_workers=4)
    assert result["passed"], result
    assert result["events_canaries"] == ["canary-start", "canary-end"]


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"after": stack(api={"oom": True, "restarts": 1})}, "container OOM killed: api"),
        (
            {"after": stack(db={"restarts": 1, "started": "2026-12-20T10:31:00Z"})},
            "container restarted: db",
        ),
        (
            {"after": stack(redis={"status": "exited", "exit_code": 137, "health": None})},
            "container stopped: redis",
        ),
        ({"after": stack(api={"health": "unhealthy"})}, "container lost health: api"),
        ({"after": [*stack(), container("api", "c3b")]}, "container appeared during load"),
        ({"after": [c for c in stack() if c["Id"] != "c4"]}, "container disappeared"),
    ],
)
def test_container_failures_are_detected(overrides, expected):
    result = infra.analyze(evidence(**overrides), expected_workers=4)
    assert not result["passed"]
    assert any(f.startswith(expected) for f in result["failures"]), result["failures"]


def test_transient_failure_seen_only_in_events_is_detected():
    # Restarted and healthy again by the end: final inspection alone could miss it.
    events = [*evidence()["events"], event("oom", "api"), event("die", "api", exitCode="137"),
              event("start", "api"), event("health_status: unhealthy", "db")]  # fmt: skip
    failures = infra.analyze(evidence(events=events), expected_workers=4)["failures"]
    assert "docker event oom: api" in failures
    assert "docker event die: api exitCode=137" in failures
    assert "docker event start: api" in failures
    assert "docker event health_status: unhealthy: db" in failures


@pytest.mark.parametrize(
    ("service", "line", "finding"),
    [
        ("api", "[CRITICAL] WORKER TIMEOUT (pid:9)", "gunicorn_worker_timeout"),
        (
            "api",
            "[ERROR] Worker (pid:9) was sent SIGKILL! Perhaps out of memory?",
            "gunicorn_worker_killed",
        ),
        ("api", "[INFO] Worker exiting (pid: 9)", "gunicorn_worker_exit"),
        ("api", "[INFO] Booting worker with pid: 31", "gunicorn_worker_boot"),
        ("api", "django.db.utils.OperationalError: connection to server failed", "database_error"),
        ("api", "redis.exceptions.ConnectionError: Error 111 connecting", "redis_error"),
        ("db", "PANIC:  could not write to file pg_wal/xlogtemp.31", "postgres_panic"),
        (
            "db",
            "LOG:  server process (PID 77) was terminated by signal 9: Killed",
            "postgres_crash",
        ),
        ("db", "FATAL:  sorry, too many clients already", "postgres_resources"),
        ("redis", "OOM command not allowed when used memory > 'maxmemory'", "redis_oom"),
        ("redis", "MISCONF Redis is configured to save RDB snapshots", "redis_persistence"),
        (
            "proxy",
            "[error] 29#29: *1 connect() failed (111: Connection refused) while "
            "connecting to upstream",
            "proxy_upstream",
        ),
        (
            "proxy",
            '172.18.0.1 - - "POST /api/v1/edge/v2/x/batches/ HTTP/1.1" 502 157',
            "proxy_gateway_status",
        ),
    ],
)
def test_service_failures_in_logs_are_detected(service, line, finding):
    logs = {**evidence()["logs"], service: line}
    result = infra.analyze(evidence(logs=logs), expected_workers=4)
    assert not result["passed"]
    assert finding in result["log_findings"][service]


def test_gunicorn_worker_replacement_is_detected_from_sampled_pids():
    replaced = samples([(8, 9, 10, 11)] * 5 + [(8, 9, 10, 31)] * 5)
    failures = infra.analyze(evidence(samples=replaced), expected_workers=4)["failures"]
    assert "gunicorn workers replaced: 5 distinct PIDs for 4" in failures
    short = samples([(8, 9, 10, 11), (8, 9, 10)])
    failures = infra.analyze(evidence(samples=short), expected_workers=4)["failures"]
    assert "gunicorn workers missing in a sample: minimum 3 of 4" in failures


def test_readiness_failure_after_load_is_detected():
    result = infra.analyze(evidence(ready_status=503), expected_workers=4)
    assert "readiness after load returned 503" in result["failures"]


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"before": None}, "container inspection before or after the load"),
        ({"events": None}, "docker events stream"),
        ({"events_alive": False}, "docker events stream stopped before the end of the load"),
        ({"events": [canary("canary-start")]}, "events canaries seen 1 of 2 (start and end)"),
        ({"events": [*evidence()["events"], "{truncated"]}, "1 unreadable docker events lines"),
        ({"logs": {"api": "", "db": "", "redis": ""}}, "proxy log"),
        ({"samples": None}, "sampler samples"),
        ({"samples": ["{}"]}, "sampler recorded no gunicorn worker samples"),
        ({"ready_status": None}, "readiness after load"),
        (
            {
                "before": [c for c in stack() if c["Id"] != "c2"],
                "after": [c for c in stack() if c["Id"] != "c2"],
            },
            "no redis container in the inspection",
        ),
    ],
)
def test_missing_evidence_fails_closed(overrides, expected):
    result = infra.analyze(evidence(**overrides), expected_workers=4)
    assert not result["passed"]
    assert expected in result["missing_evidence"]


def test_canary_container_is_not_part_of_the_stack():
    probe = container("", "c-canary", status="exited", health=None)
    probe["Config"]["Labels"] = {infra.CANARY_LABEL: infra.CANARY_VALUE}
    result = infra.analyze(evidence(after=[*stack(), probe]), expected_workers=4)
    assert result["passed"], result["failures"]


# ----------------------------------------------------------------------- sanitization

PACKAGER_REFUSAL = re.compile(
    r"BEGIN [A-Z ]*PRIVATE KEY|POSTGRES_PASSWORD=|REDIS_PASSWORD=|DJANGO_SECRET_KEY="
    r'|CREDENTIAL_ENCRYPTION_KEYS=|"token" *: *"[^"]{16,}"|Authorization: (Bearer|Edge) [A-Za-z0-9]'
)  # the refusal pattern of the transfer package's collect-evidence.sh

RAW = """\
2026-12-20T10:00:01Z Authorization: Edge 4f1c2b9a8d7e6f5a4b3c2d1e0f9a8b7c
2026-12-20T10:00:02Z header Bearer eyJhbGciOiJIUzI1NiJ9.payload.signature
2026-12-20T10:00:03Z connecting postgresql://ums:hunter2-db-pass@db:5432/ums
2026-12-20T10:00:04Z settings POSTGRES_PASSWORD=hunter2-db-pass REDIS_PASSWORD=r3dis
2026-12-20T10:00:05Z {"token": "abcdefghijklmnopqrstuvwxyz012345", "status": 1}
2026-12-20T10:00:06Z cookie sessionid=k1j2h3g4f5; csrftoken=zz99
-----BEGIN PRIVATE KEY-----
MIIEvQIBADANBgkqhkiG9w0BAQEFAASC
-----END PRIVATE KEY-----
2026-12-20T10:00:07Z [INFO] Booting worker with pid: 31
"""


def test_sanitizer_removes_credentials_and_keeps_failure_signatures():
    clean = infra.sanitize(RAW)
    for secret in ("4f1c2b9a8d7e6f5a", "eyJhbGci", "hunter2-db-pass", "r3dis",
                   "abcdefghijklmnop", "k1j2h3g4f5", "zz99", "MIIEvQIBADAN"):  # fmt: skip
        assert secret not in clean, secret
    assert not PACKAGER_REFUSAL.search(clean)
    assert "Booting worker with pid: 31" in clean  # analysis still sees the failure


def test_command_line_writes_sanitized_evidence_and_fails_closed(tmp_path, monkeypatch, capsys):
    raw, out = tmp_path / "raw", tmp_path / "evidence"
    raw.mkdir()
    data = evidence()
    (raw / "inspect-before.json").write_text(json.dumps(data["before"]))
    (raw / "inspect-after.json").write_text(json.dumps(data["after"]))
    (raw / "events.jsonl").write_text("\n".join(data["events"]))
    for service, text in data["logs"].items():
        (raw / f"{service}.log").write_text(text + "\n" + RAW)
    sampled = tmp_path / "sampler.jsonl"
    sampled.write_text("\n".join(data["samples"]))

    def run(*extra):
        monkeypatch.setattr(sys, "argv", [
            "perf01_infrastructure.py", "--raw", str(raw), "--samples", str(sampled),
            "--workers", "4", "--logs-out", str(out / "logs"),
            "--output", str(out / "infrastructure.json"), *extra,
        ])  # fmt: skip
        return infra.main()

    # RAW contains a worker boot line, so the api log reports a replacement.
    assert run("--ready-status", "200", "--events-alive", "true") == 1
    written = "".join(p.read_text() for p in (out / "logs").iterdir())
    assert "hunter2-db-pass" not in written and not PACKAGER_REFUSAL.search(written)
    for service in ("api", "db", "redis", "proxy"):
        (raw / f"{service}.log").write_text(data["logs"][service] + "\n")
    assert run("--ready-status", "200", "--events-alive", "true") == 0
    assert run("--events-alive", "true") == 3  # readiness not recorded
    assert run("--ready-status", "200", "--events-alive", "false") == 3
    summary = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert summary["missing_evidence"] == [
        "docker events stream stopped before the end of the load"
    ]


def test_attempts_are_tagged_with_time_phase_and_batch():
    server = FakeServer(quota=480, window=2)
    # Some 2 s window always holds >= 8 ticks (640 observations; quota 480) at any alignment.
    ticks = compressed([("overload", 16, 1)], step=0.25)
    ledger, _, _ = simulate(server, ticks, drain=10.0)
    refused = [a for a in ledger.attempts if a["status"] == 429]
    assert refused
    for item in refused:
        assert item["phase"] == "overload" and item["batch_id"] in ledger.batches
        assert item["t0"] <= item["t1"] <= time.time()
        assert item["shape"]["envelope"] and item["class"] == "admission_quota"
        assert datetime.fromtimestamp(item["t0"], UTC).year >= 2026
