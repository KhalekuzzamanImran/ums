"""Infrastructure failure detection around a PERF-01 load window (qualification only).

The launcher collects raw evidence while the stack is still up and calls this script:

- ``docker inspect`` of every project container before and after the load;
- a live ``docker events`` stream (container oom, die, kill, stop, start, restart and
  health changes) for the whole window, with one canary container run at the start and
  one at the end to prove the stream was capturing throughout;
- api, db, redis and proxy logs since the load started;
- the sampler's samples (Gunicorn worker PIDs every 5 s);
- the readiness status after the load.

Any container lifecycle change, OOM kill, restart, health loss, Gunicorn worker exit or
replacement, database/Redis/proxy failure log line, or failed readiness fails the run.
Missing or unreadable evidence also fails it (fail closed). Logs are sanitized before
they are written to the evidence directory; raw logs stay in the launcher's temporary
work directory, which is deleted.

Exit codes: 0 passed, 1 infrastructure failure, 3 required evidence missing.
"""

import argparse
import json
import re
import sys
from pathlib import Path

REQUIRED_LOGS = ("api", "db", "redis", "proxy")
CANARY_LABEL = "common-ums.qualification"
CANARY_VALUE = "events-canary"
LIFECYCLE = ("oom", "die", "kill", "stop", "start", "restart", "health_status")

# Failure signatures per service. Matching is case-sensitive unless noted.
FAILURE_PATTERNS = {
    "api": [
        ("gunicorn_worker_timeout", re.compile(r"WORKER TIMEOUT")),
        ("gunicorn_worker_killed", re.compile(r"was sent SIG[A-Z]+|Perhaps out of memory")),
        ("gunicorn_worker_exit", re.compile(r"Worker exiting \(pid")),
        ("gunicorn_worker_boot", re.compile(r"Booting worker with pid")),
        ("gunicorn_master_exit", re.compile(r"Shutting down: Master|Reason: Worker failed")),
        ("database_error", re.compile(r"OperationalError|InterfaceError|too many clients")),
        ("redis_error", re.compile(r"redis\.exceptions\.\w+|ConnectionError: Error \d+")),
    ],
    "db": [
        ("postgres_panic", re.compile(r"\bPANIC:")),
        ("postgres_crash", re.compile(r"terminated by signal|crash of another server process")),
        ("postgres_recovery", re.compile(r"database system is in recovery mode|was interrupted")),
        ("postgres_resources", re.compile(r"out of memory|could not fork|too many clients")),
        ("postgres_disk", re.compile(r"No space left on device|could not write to file")),
    ],
    "redis": [
        ("redis_oom", re.compile(r"OOM command not allowed|Out Of Memory", re.IGNORECASE)),
        ("redis_persistence", re.compile(r"MISCONF|Background saving error|Failed opening")),
        ("redis_restart", re.compile(r"Server initialized|Ready to accept connections")),
    ],
    "proxy": [
        (
            "proxy_upstream",
            re.compile(
                r"connect\(\) failed|upstream prematurely closed|upstream timed out"
                r"|no live upstreams|\[(crit|alert|emerg)\]"
            ),
        ),  # fmt: skip
        ("proxy_gateway_status", re.compile(r'" (502|504) \d+')),
    ],
}

REDACTIONS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
     "[REDACTED PRIVATE KEY]"),
    # Whole assignment, so the evidence packager's name-based refusal does not trip.
    (re.compile(r"\b(?:POSTGRES_PASSWORD|REDIS_PASSWORD|DJANGO_SECRET_KEY"
                r"|CREDENTIAL_ENCRYPTION_KEYS)=\S*"), "[REDACTED SETTING]"),
    (re.compile(r"(?i)(authorization\s*[:=]\s*)(\S+)(\s+\S+)?"), r"\1[REDACTED]"),
    (re.compile(r"\b(Edge|Bearer|Token)\s+[A-Za-z0-9._~+/=-]{12,}"), r"\1 [REDACTED]"),
    (re.compile(r"(?i)\b([a-z_]*(?:password|passwd|secret|token|api[_-]?key)[a-z_]*)"
                r"(\"?\s*[:=]\s*\"?)[^\s\",;&]+"), r"\1\2[REDACTED]"),
    (re.compile(r"\b(postgres(?:ql)?|redis|rediss|amqp)://[^\s/@]*@"), r"\1://[REDACTED]@"),
    (re.compile(r"(?i)(sessionid|csrftoken)=[^\s;]+"), r"\1=[REDACTED]"),
]  # fmt: skip


def sanitize(text):
    for pattern, replacement in REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


def containers(inspected):
    """Map container id -> the facts that matter, from ``docker inspect`` output."""
    result = {}
    for item in inspected:
        state = item.get("State") or {}
        labels = (item.get("Config") or {}).get("Labels") or {}
        if labels.get(CANARY_LABEL) == CANARY_VALUE:
            continue  # the events canary is not a stack container
        result[item["Id"]] = {
            "name": item.get("Name", "").lstrip("/"),
            "service": labels.get("com.docker.compose.service", "?"),
            "restart_count": item.get("RestartCount", 0),
            "status": state.get("Status"),
            "oom_killed": bool(state.get("OOMKilled")),
            "exit_code": state.get("ExitCode"),
            "started_at": state.get("StartedAt"),
            "health": (state.get("Health") or {}).get("Status"),
        }
    return result


def compare_containers(before, after):
    failures = []
    for cid, old in before.items():
        new = after.get(cid)
        tag = f"{old['service']} ({old['name']})"
        if new is None:
            failures.append(f"container disappeared during load: {tag}")
            continue
        if new["oom_killed"]:
            failures.append(f"container OOM killed: {tag}")
        if new["restart_count"] > old["restart_count"]:
            failures.append(
                f"container restarted: {tag} restart_count "
                f"{old['restart_count']} -> {new['restart_count']}"
            )
        if new["started_at"] != old["started_at"] and old["status"] == "running":
            failures.append(f"container restarted (start time changed): {tag}")
        if old["status"] == "running" and new["status"] != "running":
            failures.append(f"container stopped: {tag} status={new['status']} "
                            f"exit_code={new['exit_code']}")  # fmt: skip
        if old["health"] == "healthy" and new["health"] != "healthy":
            failures.append(f"container lost health: {tag} health={new['health']}")
    for cid, new in after.items():
        if cid not in before:
            failures.append(f"container appeared during load (replacement): "
                            f"{new['service']} ({new['name']})")  # fmt: skip
    for cid, old in before.items():
        if old["oom_killed"] and cid in after:
            failures.append(f"container was already OOM killed before load: {old['service']}")
    return failures


def event_action(event):
    return event.get("Action") or event.get("status") or ""


def analyze_events(lines):
    """Return (failures, canaries_seen, unreadable_lines)."""
    failures, canaries, unreadable = [], [], 0
    for line in lines:
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            unreadable += 1
            continue
        attributes = (event.get("Actor") or {}).get("Attributes") or {}
        action = event_action(event)
        if attributes.get(CANARY_LABEL) == CANARY_VALUE:
            if action == "die":
                canaries.append(attributes.get("name", "canary"))
            continue
        kind = action.split(":")[0].strip()
        if kind not in LIFECYCLE:
            continue
        if kind == "health_status" and action.endswith("healthy") and "unhealthy" not in action:
            continue  # returning to healthy is not itself a failure; the loss was reported
        service = attributes.get("com.docker.compose.service", attributes.get("name", "?"))
        detail = f" exitCode={attributes['exitCode']}" if "exitCode" in attributes else ""
        failures.append(f"docker event {action}: {service}{detail}")
    return failures, canaries, unreadable


def analyze_logs(service, text):
    findings = {}
    for name, pattern in FAILURE_PATTERNS.get(service, []):
        hits = [line for line in text.splitlines() if pattern.search(line)]
        if hits:
            findings[name] = {"count": len(hits), "first": hits[0][:300]}
    return findings


def analyze_workers(sample_lines, expected):
    """Gunicorn worker PIDs seen by the sampler: a replacement shows up as a new PID."""
    pids, readable, counts = set(), 0, []
    for line in sample_lines:
        try:
            sample = json.loads(line)
        except ValueError:
            continue
        workers = sample.get("workers")
        if not isinstance(workers, list):
            continue
        readable += 1
        counts.append(len(workers))
        pids.update(w.get("pid") for w in workers if w.get("pid") is not None)
    failures = []
    if readable and len(pids) > expected:
        failures.append(f"gunicorn workers replaced: {len(pids)} distinct PIDs for {expected}")
    if readable and min(counts) < expected:
        failures.append(
            f"gunicorn workers missing in a sample: minimum {min(counts)} of {expected}"
        )
    return failures, {"samples": readable, "distinct_pids": len(pids)}


def analyze(evidence, expected_workers):
    """Pure analysis of collected evidence (dict of already-read inputs)."""
    missing, failures = [], []
    before, after = evidence.get("before"), evidence.get("after")
    if not before or not after:
        missing.append("container inspection before or after the load")
    else:
        failures += compare_containers(containers(before), containers(after))
        services = {c["service"] for c in containers(before).values()}
        for service in REQUIRED_LOGS:
            if service not in services:
                missing.append(f"no {service} container in the inspection")

    events = evidence.get("events")
    canaries = []
    if events is None:
        missing.append("docker events stream")
    else:
        event_failures, canaries, unreadable = analyze_events(events)
        failures += event_failures
        if unreadable:
            missing.append(f"{unreadable} unreadable docker events lines")
        if not evidence.get("events_alive"):
            missing.append("docker events stream stopped before the end of the load")
        if len(canaries) < 2:
            missing.append(f"events canaries seen {len(canaries)} of 2 (start and end)")

    log_findings = {}
    for service in REQUIRED_LOGS:
        text = (evidence.get("logs") or {}).get(service)
        if text is None:
            missing.append(f"{service} log")
            continue
        found = analyze_logs(service, text)
        if found:
            log_findings[service] = found
            failures += [f"{service} log: {name} x{v['count']}" for name, v in found.items()]

    samples = evidence.get("samples")
    worker_facts = None
    if samples is None:
        missing.append("sampler samples")
    else:
        worker_failures, worker_facts = analyze_workers(samples, expected_workers)
        failures += worker_failures
        if not worker_facts["samples"]:
            missing.append("sampler recorded no gunicorn worker samples")

    ready = evidence.get("ready_status")
    if ready is None:
        missing.append("readiness after load")
    elif ready != 200:
        failures.append(f"readiness after load returned {ready}")

    return {
        "passed": not failures and not missing,
        "failures": failures,
        "missing_evidence": missing,
        "log_findings": log_findings,
        "workers": worker_facts,
        "events_canaries": canaries,
        "containers_before": containers(before or []),
        "containers_after": containers(after or []),
    }


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def _read_lines(path):
    try:
        return Path(path).read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--raw", type=Path, required=True, help="Launcher work directory.")
    parser.add_argument("--samples", type=Path, required=True)
    parser.add_argument("--workers", type=int, required=True)
    parser.add_argument("--ready-status", type=int)
    parser.add_argument("--events-alive", choices=("true", "false"), required=True)
    parser.add_argument("--logs-out", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    logs = {}
    args.logs_out.mkdir(parents=True, exist_ok=True)
    for service in REQUIRED_LOGS:
        lines = _read_lines(args.raw / f"{service}.log")
        if lines is None:
            continue
        clean = sanitize("\n".join(lines))
        (args.logs_out / f"{service}.log").write_text(clean + "\n", encoding="utf-8")
        logs[service] = clean
    evidence = {
        "before": _read_json(args.raw / "inspect-before.json"),
        "after": _read_json(args.raw / "inspect-after.json"),
        "events": _read_lines(args.raw / "events.jsonl"),
        "events_alive": args.events_alive == "true",
        "logs": logs,
        "samples": _read_lines(args.samples),
        "ready_status": args.ready_status,
    }
    if evidence["events"] is not None:
        (args.logs_out / "docker-events.jsonl").write_text(
            sanitize("\n".join(evidence["events"])) + "\n", encoding="utf-8"
        )
    result = analyze(evidence, args.workers)
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("passed", "failures", "missing_evidence")}))
    if result["missing_evidence"]:
        return 3
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
