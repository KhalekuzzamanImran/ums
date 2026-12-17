"""Cross-process edge admission qualification on the disposable production stack.

Run by ``qualify_production.ps1 -Admission`` after the synthetic collectors are seeded.
Every request goes over verified HTTPS through the TLS proxy to Gunicorn worker
processes; the access log records each request's worker PID, so the evidence shows the
requests were served by different processes. Faults are injected only into the
disposable Compose project:

- a request is held inside its admitted transaction by an uncommitted conflicting
  ``EdgeReceipt`` row (same collector and batch ID) in a separate database session;
- Redis leases are expired with ``redis-cli`` and Redis itself is stopped and started;
- the Gunicorn worker serving a held request is killed with SIGKILL.

The stack runs with deliberately small limits (``EDGE_INGESTION_*``): 12 requests and
600 observations per collector per minute, 1000 observations per tenant per minute and
a concurrency of 4 per collector.
"""

import argparse
import json
import re
import ssl
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path
from shutil import which
from uuid import UUID, uuid4

from benchmark_collector_https import LoopbackHTTPSConnection

REQUESTS, COLLECTOR_VOLUME, TENANT_VOLUME, CONCURRENCY = 12, 600, 1000, 4
ACCESS = re.compile(r"<(?P<pid>\d+)> (?P<status>\d{3}) (?P<path>\S+) probe=(?P<probe>[0-9a-f]{32})")

QUERY = """
import json
import sys
import django
django.setup()
from django.db import connection
from apps.edge.models import EdgeReceipt
from apps.telemetry.models import NumericTelemetry, StateTelemetry
request = json.loads(sys.argv[1])
batches = [str(b) for b in EdgeReceipt.objects.filter(
    collector__public_id__in=request["collectors"], batch_id__in=request["batches"]
).values_list("batch_id", flat=True)]
with connection.cursor() as cursor:
    cursor.execute(
        "SELECT client_port FROM pg_stat_activity WHERE wait_event_type = 'Lock'"
        " AND backend_type = 'client backend' AND datname = current_database()"
    )
    waiting = [row[0] for row in cursor.fetchall()]
print(json.dumps({
    "receipts": batches,
    "telemetry": NumericTelemetry.objects.count() + StateTelemetry.objects.count(),
    "lock_waiters": waiting,
}))
"""

# Inside the API container: the PID owning a TCP socket with the given local port,
# and the Gunicorn worker PIDs (children of the master, PID 1).
PROCESSES = """
import os
import sys
port = int(sys.argv[1]) if len(sys.argv) > 1 else None
inodes = set()
for table in ("/proc/net/tcp", "/proc/net/tcp6"):
    try:
        lines = open(table).read().splitlines()[1:]
    except OSError:
        continue
    for line in lines:
        fields = line.split()
        if port is not None and int(fields[1].rsplit(":", 1)[1], 16) == port:
            inodes.add(fields[9])
owner, workers = None, []
for pid in filter(str.isdigit, os.listdir("/proc")):
    try:
        status = open(f"/proc/{pid}/status").read()
    except OSError:
        continue
    if "\\nPPid:\\t1\\n" in status and "gunicorn" in open(f"/proc/{pid}/cmdline").read():
        workers.append(int(pid))
    if inodes:
        try:
            links = [os.readlink(f"/proc/{pid}/fd/{fd}") for fd in os.listdir(f"/proc/{pid}/fd")]
        except OSError:
            continue
        if any(link[8:-1] in inodes for link in links if link.startswith("socket:[")):
            owner = int(pid)
print(owner if port is not None else "", sorted(workers))
"""


class Failure(AssertionError):
    pass


def check(condition, message, **details):
    if not condition:
        raise Failure(f"{message}: {json.dumps(details, default=str)}")


class Stack:
    def __init__(self, args):
        self.args = args
        self.docker = which("docker")
        environment = dict(
            line.split("=", 1)
            for line in args.env_file.read_text(encoding="ascii").splitlines()
            if "=" in line
        )
        self.redis_password = environment["REDIS_PASSWORD"]
        self.context = ssl.create_default_context(cafile=str(args.certificate))
        self.probes = {}
        self.clock = count()

    def compose(self, *arguments, stdin=None, check_exit=True, timeout=120):
        command = [
            self.docker,
            "compose",
            "-p",
            self.args.project,
            "-f",
            str(self.args.compose_file),
            "--env-file",
            str(self.args.env_file),
            *arguments,
        ]
        result = subprocess.run(  # noqa: S603 - fixed docker CLI, disposable project only
            command, input=stdin, capture_output=True, text=True, timeout=timeout, check=False
        )
        if check_exit and result.returncode:
            raise Failure(f"docker compose {arguments[0]} failed: {result.stderr[-800:]}")
        return result.stdout

    def redis(self, *command):
        return self.compose(
            "exec",
            "-T",
            "redis",
            "redis-cli",
            "--no-auth-warning",
            "-a",
            self.redis_password,
            "-n",
            "0",
            *command,
        ).strip()

    def query(self, collectors=(), batches=()):
        payload = json.dumps({"collectors": list(collectors), "batches": list(batches)})
        return json.loads(self.compose("exec", "-T", "api", "python", "-c", QUERY, payload))

    def processes(self, port=None):
        extra = [str(port)] if port is not None else []
        owner, workers = self.compose("exec", "-T", "api", "python", "-c", PROCESSES, *extra).split(
            " ", 1
        )
        return (int(owner) if owner else None), json.loads(workers)

    def call(self, collector, route, payload=None, *, token=None, path_collector=None):
        """One request on a new connection; returns (status, Retry-After, JSON body)."""
        probe = uuid4().hex
        connection = LoopbackHTTPSConnection(
            "localhost", self.args.port, context=self.context, timeout=60
        )
        target = path_collector or collector["id"]
        try:
            connection.request(
                "GET" if payload is None else "POST",
                f"/api/v1/edge/v2/{target}/{route}/?probe={probe}",
                body=None if payload is None else json.dumps(payload),
                headers={
                    "Authorization": f"Edge {token or collector['token']}",
                    "Content-Type": "application/json",
                },
            )
            response = connection.getresponse()
            body = response.read(600_000)
            status, retry = response.status, response.getheader("Retry-After")
        except OSError as exc:
            status, retry, body = f"connection:{type(exc).__name__}", None, b""
        finally:
            connection.close()
        self.probes[probe] = {"route": route, "status": status}
        try:
            parsed = json.loads(body) if body else None
        except ValueError:
            parsed = None
        return status, retry, parsed, probe

    def ping(self):
        try:
            return self.redis("PING") == "PONG"
        except (Failure, subprocess.TimeoutExpired):
            return False

    def inflight(self, collector):
        return int(self.redis("ZCARD", self.lease_key(collector)))

    def lease_key(self, collector):
        return f"common-ums:edge:v2:{{{self.args.tenant}}}:{collector['id']}:inflight"

    def fresh_window(self):
        """Wait for the start of the next Redis-clock minute (the admission window)."""
        seconds = int(self.redis("TIME").split()[0])
        time.sleep(60 - seconds % 60 + 1)

    def pids(self):
        log = self.compose("logs", "--no-log-prefix", "api")
        seen = {}
        for match in ACCESS.finditer(log):
            seen[match["probe"]] = (int(match["pid"]), int(match["status"]))
        return seen


class Hold:
    """Holds one batch's receipt slot in an uncommitted transaction until released.

    A psql session in the database container inserts the receipt row for the same
    collector and batch identifier and stays inside its transaction, so the API request
    for that batch blocks on the unique constraint. The session runs outside the
    memory-limited API container, which only serves requests during the scenario.
    """

    def __init__(self, stack, collector, batch_id):
        self.stack, self.batch_id = stack, batch_id
        # Identifiers are normalized UUIDs before they reach SQL text.
        collector_id, batch = str(UUID(collector["id"])), str(UUID(batch_id))
        self.name = f"admission-hold-{batch}"
        command = [
            stack.docker,
            "compose",
            "-p",
            stack.args.project,
            "-f",
            str(stack.args.compose_file),
            "--env-file",
            str(stack.args.env_file),
            "exec",
            "-T",
            "-e",
            f"PGAPPNAME={self.name}",
            "db",
            "psql",
            "-U",
            "ums",
            "-d",
            "ums",
            "-q",
            "-v",
            "ON_ERROR_STOP=1",
        ]
        self.process = subprocess.Popen(  # noqa: S603 - fixed docker CLI, disposable project
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.process.stdin.write(
            "BEGIN;\n"  # noqa: S608 - UUID-normalized identifiers only
            "INSERT INTO edge_edgereceipt (public_id, created_at, updated_at, collector_id,"
            " batch_id, payload_digest, acknowledgment)"
            f" SELECT gen_random_uuid(), now(), now(), id, '{batch}', repeat('0', 64), '{{}}'"
            f" FROM edge_edgecollector WHERE public_id = '{collector_id}';\n"
        )
        self.process.stdin.flush()
        wait_for(
            lambda: self.state() == "idle in transaction",
            f"Could not hold the receipt row for {batch_id}",
            timeout=30,
        )

    def state(self):
        if self.process.poll() is not None:
            return f"exited:{self.process.returncode}:{self.process.stderr.read()[-300:]}"
        return self.session()

    def session(self):
        """The hold's server session state; empty once the session has ended."""
        return self.stack.compose(
            "exec",
            "-T",
            "db",
            "psql",
            "-U",
            "ums",
            "-d",
            "ums",
            "-At",
            "-c",
            f"SELECT state FROM pg_stat_activity WHERE application_name = '{self.name}'",  # noqa: S608
        ).strip()

    def release(self):
        self.process.stdin.write("ROLLBACK;\n\\q\n")
        self.process.stdin.close()
        try:
            self.process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.process.kill()
        check(
            self.process.returncode == 0 and self.session() == "",
            "Hold did not roll back",
            returncode=self.process.returncode,
        )


class Workload:
    def __init__(self, stack, collector, configurations):
        self.stack, self.collector, self.configurations = stack, collector, configurations

    def batch(self, observations, batch_id=None, value=1):
        """A batch of ``observations`` points spread over this collector's assignments."""
        groups, remaining = [], observations
        stamp = datetime.now(UTC) - timedelta(seconds=3)
        for config in self.configurations:
            if not remaining:
                break
            points = config["points"][:remaining]
            remaining -= len(points)
            groups.append(
                {
                    "assignment_id": config["assignment_id"],
                    "revision": config["revision"],
                    "observations": [
                        {
                            "point_id": point["id"],
                            "observed_at": (
                                stamp + timedelta(microseconds=next(self.stack.clock))
                            ).isoformat(),
                            "quality": "GOOD",
                            "value": value if point["kind"] == "NUMERIC" else "on",
                        }
                        for point in points
                    ],
                }
            )
        check(not remaining, "Not enough acknowledged points", requested=observations)
        return {"batch_id": batch_id or str(uuid4()), "groups": groups}

    def send(self, payload):
        return self.stack.call(self.collector, "batches", payload)


def prepare(stack, collector, assignments):
    configurations = []
    for assignment in collector["assignments"][:assignments]:
        status, _, config, _ = stack.call(collector, f"assignments/{assignment}/configuration")
        check(status == 200, "Configuration fetch failed", status=status)
        status, _, _, _ = stack.call(
            collector,
            f"assignments/{assignment}/acknowledgment",
            {"revision": config["revision"], "checksum": config["checksum"]},
        )
        check(status in (200, 204), "Acknowledgment failed", status=status)
        configurations.append(config)
    return Workload(stack, collector, configurations)


def wait_for(predicate, message, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.5)
    raise Failure(message)


def request_rate(stack, load):
    """Concurrent single-observation batches from one collector across workers."""
    stack.fresh_window()
    payloads = [load.batch(1) for _ in range(30)]
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
        results = list(pool.map(load.send, payloads))
    statuses = [status for status, *_ in results]
    accepted = [
        payload["batch_id"]
        for payload, (status, *_) in zip(payloads, results, strict=True)
        if status == 200
    ]
    stored = stack.query([load.collector["id"]], [p["batch_id"] for p in payloads])["receipts"]
    check(
        statuses.count(200) == REQUESTS and statuses.count(429) == 30 - REQUESTS,
        "Request rate not enforced exactly across workers",
        statuses=statuses,
    )
    check(
        all(retry and 1 <= int(retry) <= 60 for status, retry, *_ in results if status == 429),
        "429 without a bounded Retry-After",
    )
    check(sorted(stored) == sorted(accepted), "Receipts differ from accepted requests")
    return {
        "accepted": len(accepted),
        "limited": statuses.count(429),
        "probes": [probe for *_, probe in results],
        "accepted_probes": [probe for status, *_, probe in results if status == 200],
    }


def observation_rate(stack, load):
    stack.fresh_window()
    statuses = [load.send(load.batch(150))[0] for _ in range(5)]
    single = load.send(load.batch(1))[0]
    check(
        statuses == [200, 200, 200, 200, 429] and single == 429,
        "Collector observation rate not enforced",
        statuses=statuses,
        single=single,
    )
    return {"statuses": statuses, "single_after_quota": single}


def tenant_quota(stack, first, second):
    stack.fresh_window()
    first_statuses = [first.send(first.batch(150))[0] for _ in range(4)]
    second_statuses = [second.send(second.batch(150))[0] for _ in range(2)]
    over_tenant = second.send(second.batch(150))[0]
    to_limit = second.send(second.batch(100))[0]
    beyond = second.send(second.batch(1))[0]
    check(
        first_statuses == [200] * 4 and second_statuses == [200] * 2,
        "Tenant budget refused early",
        first=first_statuses,
        second=second_statuses,
    )
    check(
        (over_tenant, to_limit, beyond) == (429, 200, 429),
        "Tenant-wide quota not enforced across collectors",
        over_tenant=over_tenant,
        to_limit=to_limit,
        beyond=beyond,
    )
    return {
        "first": first_statuses,
        "second": second_statuses,
        "over_tenant": over_tenant,
        "exactly_at_limit": to_limit,
        "beyond_limit": beyond,
    }


def leases(stack, load):
    """Concurrency admission, lease expiry, late release and the commit boundary."""
    stack.fresh_window()
    before = stack.query()["telemetry"]
    payloads = {name: load.batch(1) for name in ("b1", "b2", "b3", "b4", "b5", "b6")}
    holds = {
        name: Hold(stack, load.collector, payloads[name]["batch_id"])
        for name in ("b1", "b2", "b3", "b4", "b5")
    }
    with ThreadPoolExecutor(max_workers=6) as pool:
        held = {name: pool.submit(load.send, payloads[name]) for name in ("b1", "b2", "b3", "b4")}
        wait_for(
            lambda: (
                stack.inflight(load.collector) == CONCURRENCY
                and len(stack.query()["lock_waiters"]) == 4
            ),
            "Four admitted requests were not held in flight",
        )
        concurrent = load.send(payloads["b6"])
        check(
            concurrent[0] == 429 and concurrent[1] == "1",
            "Concurrency limit not enforced across workers",
            status=concurrent[0],
            retry=concurrent[1],
        )

        key = stack.lease_key(load.collector)
        members = stack.redis("ZRANGE", key, "0", "-1").split()
        for member in members:
            stack.redis("ZADD", key, "XX", "0", member)
        replacement = pool.submit(load.send, payloads["b5"])
        wait_for(
            lambda: stack.inflight(load.collector) == 1 and len(stack.query()["lock_waiters"]) == 5,
            "Replacement request was not admitted after lease expiry",
        )

        for name in ("b1", "b2", "b3", "b4"):
            holds[name].release()
        expired = {name: future.result(timeout=60)[0] for name, future in held.items()}
        surviving = stack.inflight(load.collector)
        holds["b5"].release()
        replacement_status = replacement.result(timeout=60)[0]

    state = stack.query([load.collector["id"]], [p["batch_id"] for p in payloads.values()])
    check(
        all(status == 503 for status in expired.values()),
        "Expired leases committed instead of rolling back",
        statuses=expired,
    )
    check(
        surviving == 1, "A late release removed the replacement's reservation", inflight=surviving
    )
    check(replacement_status == 200, "Replacement request failed", status=replacement_status)
    check(
        state["receipts"] == [payloads["b5"]["batch_id"]] and state["telemetry"] == before + 1,
        "Rolled-back requests persisted data",
        state=state,
        before=before,
    )

    replay = load.send(payloads["b1"])[0]
    # A resubmitted batch ID returns the stored receipt of the original delivery.
    first_receipt = load.send(payloads["b5"])
    duplicate = load.send(payloads["b5"])
    altered = dict(
        payloads["b1"], groups=load.batch(1, payloads["b1"]["batch_id"], value=2)["groups"]
    )
    conflict = load.send(altered)[0]
    after = stack.query(
        [load.collector["id"]], [payloads["b1"]["batch_id"], payloads["b5"]["batch_id"]]
    )
    check(replay == 200, "A rolled-back batch could not be replayed", status=replay)
    check(
        first_receipt[0] == duplicate[0] == 200
        and first_receipt[2] == duplicate[2]
        and duplicate[2]["batch_id"] == payloads["b5"]["batch_id"]
        and duplicate[2]["inserted"] == 1,
        "Duplicate submission did not return the durable receipt",
        receipt=duplicate[2],
    )
    check(
        conflict in (400, 409),
        "A reused batch ID with different content was accepted",
        status=conflict,
    )
    check(
        sorted(after["receipts"])
        == sorted([payloads["b1"]["batch_id"], payloads["b5"]["batch_id"]])
        and after["telemetry"] == before + 2,
        "Duplicate or conflicting persistence",
        state=after,
    )
    return {
        "concurrency_limited": concurrent[0],
        "retry_after": concurrent[1],
        "expired_lease_statuses": expired,
        "inflight_after_late_releases": surviving,
        "replacement_status": replacement_status,
        "replay_status": replay,
        "duplicate_receipt": duplicate[2],
        "conflicting_reuse_status": conflict,
    }


def worker_termination(stack, load):
    stack.fresh_window()
    before = stack.query()["telemetry"]
    _, workers_before = stack.processes()
    payload = load.batch(1)
    hold = Hold(stack, load.collector, payload["batch_id"])
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(load.send, payload)
        wait_for(lambda: len(stack.query()["lock_waiters"]) == 1, "Request was not held")
        [port] = stack.query()["lock_waiters"]
        victim, _ = stack.processes(port)
        check(
            victim in workers_before,
            "Held request is not on a Gunicorn worker",
            victim=victim,
            workers=workers_before,
        )
        stack.compose(
            "exec",
            "-T",
            "api",
            "python",
            "-c",
            "import os, signal, sys; os.kill(int(sys.argv[1]), signal.SIGKILL)",
            str(victim),
        )
        killed_status = pending.result(timeout=60)[0]
    hold.release()
    wait_for(
        lambda: (
            len(stack.processes()[1]) == len(workers_before) and victim not in stack.processes()[1]
        ),
        "Gunicorn did not replace the killed worker",
        timeout=60,
    )
    orphaned = stack.inflight(load.collector)
    state = stack.query([load.collector["id"]], [payload["batch_id"]])
    check(
        killed_status != 200 and not state["receipts"] and state["telemetry"] == before,
        "The killed request persisted data",
        status=killed_status,
        state=state,
    )
    retried = load.send(payload)[0]
    after = stack.query([load.collector["id"]], [payload["batch_id"]])
    check(
        retried == 200
        and after["receipts"] == [payload["batch_id"]]
        and after["telemetry"] == before + 1,
        "Retry after worker loss failed",
        status=retried,
    )
    started = time.monotonic()
    wait_for(
        lambda: stack.inflight(load.collector) == 0, "Orphaned lease did not expire", timeout=150
    )
    return {
        "workers": len(workers_before),
        "killed_pid": victim,
        "client_status": killed_status,
        "orphaned_leases": orphaned,
        "retry_status": retried,
        "orphan_expired_after_seconds": round(time.monotonic() - started, 1),
    }


def redis_outage(stack, load):
    stack.fresh_window()
    before = stack.query()["telemetry"]
    held_payload, new_payload = load.batch(1), load.batch(1)
    hold = Hold(stack, load.collector, held_payload["batch_id"])
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(load.send, held_payload)
        wait_for(
            lambda: len(stack.query()["lock_waiters"]) == 1 and stack.inflight(load.collector) == 1,
            "Request was not admitted and held",
        )
        stack.compose("stop", "redis")
        during = load.send(new_payload)
        hold.release()
        held_status = pending.result(timeout=60)[0]
    state = stack.query([load.collector["id"]], [held_payload["batch_id"], new_payload["batch_id"]])
    stack.compose("start", "redis")
    wait_for(stack.ping, "Redis did not return", timeout=60)
    check(
        during[0] == 503 and during[1] == "2" and held_status == 503,
        "Redis outage did not fail closed",
        during=during[0],
        held=held_status,
    )
    check(
        not state["receipts"] and state["telemetry"] == before,
        "Data persisted while admission was unavailable",
        state=state,
    )
    recovered = [load.send(held_payload)[0], load.send(new_payload)[0]]
    after = stack.query([load.collector["id"]], [held_payload["batch_id"], new_payload["batch_id"]])
    check(
        recovered == [200, 200]
        and len(after["receipts"]) == 2
        and after["telemetry"] == before + 2,
        "Ingestion did not recover after Redis returned",
        recovered=recovered,
        state=after,
    )
    return {
        "new_request_during_outage": during[0],
        "retry_after": during[1],
        "held_request_at_commit": held_status,
        "after_recovery": recovered,
    }


def unauthorized(stack, load, foreign):
    before = stack.query()["telemetry"]
    payload = load.batch(1)
    wrong_token = stack.call(load.collector, "batches", payload, token="x" * 43)[0]
    other_path = stack.call(
        load.collector, "batches", payload, path_collector=foreign.collector["id"]
    )[0]
    foreign_assignment = load.send(foreign.batch(1))[0]
    state = stack.query([load.collector["id"], foreign.collector["id"]], [payload["batch_id"]])
    check(
        wrong_token in (401, 403)
        and other_path in (401, 403, 404)
        and foreign_assignment in (400, 403, 404, 409),
        "Unauthorized submission accepted",
        wrong_token=wrong_token,
        other_path=other_path,
        foreign_assignment=foreign_assignment,
    )
    check(not state["receipts"] and state["telemetry"] == before, "Unauthorized data persisted")
    return {
        "wrong_token": wrong_token,
        "other_collector_path": other_path,
        "foreign_assignment": foreign_assignment,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--certificate", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--compose-file", type=Path, required=True)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    fixture = json.loads(args.fixture.read_text(encoding="utf-8-sig"))
    args.tenant = fixture["tenant"]
    collectors = fixture["collectors"]
    check(len(collectors) == 5, "Five synthetic collectors are required", count=len(collectors))

    stack = Stack(args)
    started = time.monotonic()
    evidence = {
        "limits": {
            "requests_per_minute": REQUESTS,
            "collector_observations": COLLECTOR_VOLUME,
            "tenant_observations": TENANT_VOLUME,
            "concurrency": CONCURRENCY,
        }
    }
    loads = [
        prepare(stack, collector, size)
        for collector, size in zip(collectors, (1, 2, 2, 2, 1), strict=True)
    ]
    scenarios = [
        ("request_rate", lambda: request_rate(stack, loads[0])),
        ("observation_rate", lambda: observation_rate(stack, loads[1])),
        ("tenant_quota", lambda: tenant_quota(stack, loads[2], loads[3])),
        ("leases_and_commit_boundary", lambda: leases(stack, loads[4])),
        ("worker_termination", lambda: worker_termination(stack, loads[3])),
        ("redis_outage", lambda: redis_outage(stack, loads[0])),
        ("unauthorized", lambda: unauthorized(stack, loads[0], loads[1])),
    ]
    passed = True
    for name, scenario in scenarios:
        began = time.monotonic()
        try:
            evidence[name] = scenario()
            evidence[name]["seconds"] = round(time.monotonic() - began, 1)
            print(f"Scenario {name} passed in {evidence[name]['seconds']}s", flush=True)
        except Failure as exc:
            evidence[name] = {"failed": str(exc)}
            print(f"Scenario {name} FAILED: {exc}", flush=True)
            passed = False
            break

    served = stack.pids()
    workers = {}
    for pid, status in served.values():
        workers.setdefault(pid, []).append(status)
    evidence["processes"] = {str(pid): len(statuses) for pid, statuses in workers.items()}
    if "request_rate" in evidence and "accepted_probes" in evidence["request_rate"]:
        accepted = {
            served[p][0] for p in evidence["request_rate"]["accepted_probes"] if p in served
        }
        evidence["request_rate"]["accepting_processes"] = len(accepted)
        if len(accepted) < 2:
            print("Scenario request_rate FAILED: accepted requests did not span two processes")
            passed = False
    if len(workers) < 2:
        print("FAILED: requests were not served by more than one Gunicorn process")
        passed = False
    evidence["passed"] = passed
    evidence["total_seconds"] = round(time.monotonic() - started, 1)
    args.evidence.write_text(json.dumps(evidence, indent=2, default=str), encoding="utf-8")
    print(json.dumps({"passed": passed, "processes": evidence["processes"]}), flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
