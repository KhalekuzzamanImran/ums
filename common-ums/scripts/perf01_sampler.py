"""Resource and responsiveness sampler for the PERF-01 production HTTPS workload.

Runs beside ``benchmark_multicontroller_https.py`` against the disposable production
qualification project only. Every ``--interval`` seconds it records:

- container CPU and memory (``docker stats``);
- per-process CPU and RSS of the Gunicorn workers in the API container;
- PostgreSQL connections by state, sessions waiting on locks, WAL position,
  database and telemetry index size, and committed transactions;
- Redis memory, clients and operations per second;
- host CPU and available memory (Linux ``/proc``; omitted elsewhere);
- latency and status of authenticated scoped reads over the same HTTPS proxy, which
  shows API responsiveness and request queueing while ingestion runs.

At each ``--report-after`` offset (seconds; several may be given, e.g. one per
phase) it submits a private report run and records the time until it completes.
With ``--timeline`` the offsets count from the start of load, read from the timeline
the benchmark writes when load begins (collector setup takes minutes and is excluded),
and each load phase is also summarized separately. Without it they count from the
sampler's own start.
It stops when ``--stop-file`` exists, then writes the raw samples and a summary
(peaks, percentiles, WAL generated, storage growth).
"""

import argparse
import json
import math
import ssl
import subprocess
import time
from http.client import HTTPSConnection
from pathlib import Path

DB_SQL = """
select json_build_object(
  'connections', (select count(*) from pg_stat_activity where datname = current_database()),
  'active', (select count(*) from pg_stat_activity
             where datname = current_database() and state = 'active'),
  'idle_in_transaction', (select count(*) from pg_stat_activity
             where datname = current_database() and state like 'idle in transaction%'),
  'lock_waits', (select count(*) from pg_stat_activity
             where datname = current_database() and wait_event_type = 'Lock'),
  'wal_lsn', pg_current_wal_lsn()::text,
  'wal_bytes', pg_wal_lsn_diff(pg_current_wal_lsn(), '0/0'),
  'database_bytes', pg_database_size(current_database()),
  'telemetry_index_bytes', (select index_bytes from hypertable_detailed_size('telemetry_numeric')),
  'telemetry_rows_estimate', (select coalesce(sum(n_live_tup), 0) from pg_stat_user_tables
             where relname like '%chunk%' or relname = 'telemetry_numeric'),
  'xact_commit', (select xact_commit from pg_stat_database where datname = current_database()),
  'max_connections', current_setting('max_connections')::int
)
"""


class Sampler:
    def __init__(self, args):
        self.args = args
        self.compose = [
            "docker", "compose", "-p", args.project, "-f", str(args.compose_file),
            "--env-file", str(args.env_file),
        ]  # fmt: skip
        self.redis_password = next(
            line.split("=", 1)[1]
            for line in args.env_file.read_text(encoding="utf-8").splitlines()
            if line.startswith("REDIS_PASSWORD=")
        )
        self.context = ssl.create_default_context(cafile=str(args.certificate))
        self.login = json.loads(args.login_file.read_text(encoding="utf-8-sig"))
        self.token = None
        self.cpu_previous = None

    def run(self, command, timeout=20):
        result = subprocess.run(  # noqa: S603 - fixed docker CLI, disposable project only
            command, capture_output=True, text=True, timeout=timeout, check=False
        )
        if result.returncode:
            raise RuntimeError(result.stderr.strip()[-300:])
        return result.stdout

    def containers(self):
        rows = self.run(
            ["docker", "stats", "--no-stream", "--format",
             "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}"]
        )  # fmt: skip
        result = {}
        for line in rows.splitlines():
            name, cpu, memory = line.split("\t")
            if name.startswith(self.args.project):
                service = name[len(self.args.project) + 1 :].rsplit("-", 1)[0]
                result[service] = {
                    "cpu_percent": float(cpu.rstrip("%") or 0),
                    "memory_mib": _mebibytes(memory.split("/")[0].strip()),
                }
        return result

    def workers(self):
        identifier = self.run([*self.compose, "ps", "-q", "api"]).strip()
        rows = self.run(["docker", "top", identifier, "-eo", "pid,ppid,pcpu,rss,args"])
        processes = []
        for line in rows.splitlines()[1:]:
            pid, ppid, cpu, rss, command = line.split(None, 4)
            if "gunicorn" in command:
                processes.append(
                    {"pid": int(pid), "ppid": int(ppid), "cpu_percent": float(cpu),
                     "rss_mib": round(int(rss) / 1024, 1)}
                )  # fmt: skip
        master = {p["ppid"] for p in processes} & {p["pid"] for p in processes}
        return [p for p in processes if p["pid"] not in master]

    def database(self):
        output = self.run([*self.compose, "exec", "-T", "db", "psql", "-U", "ums", "-d", "ums",
                           "-Atc", DB_SQL])  # fmt: skip
        return json.loads(output)

    def redis(self):
        output = self.run([*self.compose, "exec", "-T", "redis", "redis-cli", "--no-auth-warning",
                           "-a", self.redis_password, "info"])  # fmt: skip
        values = dict(
            line.split(":", 1) for line in output.splitlines() if ":" in line and line[0] != "#"
        )
        return {
            "used_memory_mib": round(int(values["used_memory"]) / 1048576, 2),
            "connected_clients": int(values["connected_clients"]),
            "ops_per_second": int(values["instantaneous_ops_per_sec"]),
        }

    def host(self):
        stat, meminfo = Path("/proc/stat"), Path("/proc/meminfo")
        if not stat.exists():
            return None
        fields = [int(v) for v in stat.read_text().splitlines()[0].split()[1:]]
        idle, total = fields[3] + fields[4], sum(fields)
        cpu = None
        if self.cpu_previous:
            busy = (total - self.cpu_previous[1]) - (idle - self.cpu_previous[0])
            cpu = round(100 * busy / max(1, total - self.cpu_previous[1]), 1)
        self.cpu_previous = (idle, total)
        available = next(
            int(line.split()[1]) for line in meminfo.read_text().splitlines()
            if line.startswith("MemAvailable:")
        )  # fmt: skip
        return {"cpu_percent": cpu, "available_mib": available // 1024}

    def https(self, method, path, body=None):
        """Scoped request as the fixture user; signs in again when the token expires."""
        if self.token is None:
            self.authenticate()
        status, milliseconds, payload = self.send(method, path, body)
        if status == 401:
            self.authenticate()
            status, milliseconds, payload = self.send(method, path, body)
        return status, milliseconds, payload

    def authenticate(self):
        status, _, payload = self.send("POST", "/api/v1/auth/login/", self.login, scoped=False)
        if status != 200:
            raise RuntimeError(f"Sampler sign-in failed: {status}")
        self.token = json.loads(payload)["access"]

    def send(self, method, path, body=None, scoped=True):
        connection = HTTPSConnection("localhost", self.args.port, context=self.context,
                                     timeout=30)  # fmt: skip
        started = time.monotonic()
        try:
            headers = {"Content-Type": "application/json"}
            if scoped:
                headers |= {
                    "Authorization": f"Bearer {self.token}",
                    "X-Tenant-ID": self.args.tenant,
                    "X-Organization-ID": self.args.organization,
                }
            connection.request(method, path, body=body and json.dumps(body), headers=headers)
            response = connection.getresponse()
            payload = response.read()
            return response.status, round((time.monotonic() - started) * 1000, 1), payload
        except OSError as exc:
            return type(exc).__name__, round((time.monotonic() - started) * 1000, 1), b""
        finally:
            connection.close()

    def probes(self):
        result = {}
        for name, path in (("me", "/api/v1/auth/me/"), ("sites", "/api/v1/sites/")):
            try:
                status, milliseconds, _ = self.https("GET", path)
            except RuntimeError as exc:
                status, milliseconds = str(exc), None
            result[name] = {"status": status, "ms": milliseconds}
        return result

    def report(self):
        """Submit one private report during ingestion and time it to completion."""
        request = json.loads(self.args.report_request.read_text(encoding="utf-8-sig"))
        started = time.monotonic()
        status, milliseconds, body = self.https("POST", "/api/v1/reports/runs/", request)
        outcome = {"submit_status": status, "submit_ms": milliseconds}
        if status != 202:
            return outcome
        run = json.loads(body)["id"]
        while time.monotonic() - started < 300:
            status, _, body = self.https("GET", f"/api/v1/reports/runs/{run}/")
            state = json.loads(body).get("status") if status == 200 else status
            if state in ("SUCCEEDED", "FAILED"):
                outcome.update(state=state, seconds=round(time.monotonic() - started, 2))
                return outcome
            time.sleep(1)
        outcome.update(state="TIMEOUT", seconds=300)
        return outcome

    def sample(self):
        entry = {"t": round(time.monotonic() - self.started, 1), "epoch": round(time.time(), 3)}
        for name in ("containers", "workers", "database", "redis", "host", "probes"):
            try:
                entry[name] = getattr(self, name)()
            except (RuntimeError, OSError, ValueError, KeyError, StopIteration,
                    subprocess.TimeoutExpired) as exc:  # fmt: skip
                entry[name] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
        return entry

    def loop(self):
        self.started = time.monotonic()
        samples, reports = [], []
        due = sorted(self.args.report_after)
        origin = None if self.args.timeline else time.time()
        with self.args.samples.open("w", encoding="utf-8") as stream:
            while not self.args.stop_file.exists():
                tick = time.monotonic()
                entry = self.sample()
                if origin is None and self.args.timeline.exists():
                    try:
                        windows = json.loads(self.args.timeline.read_text(encoding="utf-8"))
                        origin = min((w["start_epoch"] for w in windows), default=None)
                    except (OSError, ValueError, KeyError):
                        origin = None  # read again at the next sample
                if due and origin is not None and entry["epoch"] - origin >= due[0]:
                    due.pop(0)
                    try:
                        report = self.report()
                    except (RuntimeError, OSError, ValueError, KeyError) as exc:
                        report = {"error": f"{type(exc).__name__}: {exc}"[:300]}
                    report["at_epoch"] = entry["epoch"]
                    entry["report"] = report
                    reports.append(report)
                samples.append(entry)
                stream.write(json.dumps(entry) + "\n")
                stream.flush()
                time.sleep(max(0.0, self.args.interval - (time.monotonic() - tick)))
        summary = summarize(samples, reports)
        if self.args.timeline and self.args.timeline.exists():
            timeline = json.loads(self.args.timeline.read_text(encoding="utf-8"))
            summary["phases"] = summarize_phases(samples, reports, timeline)
        self.args.summary.write_text(json.dumps(summary, indent=2))


def _mebibytes(text):
    units = {"B": 1 / 1048576, "KiB": 1 / 1024, "MiB": 1, "GiB": 1024, "kB": 1 / 1024,
             "MB": 1, "GB": 1024}  # fmt: skip
    for unit in sorted(units, key=len, reverse=True):
        if text.endswith(unit):
            return round(float(text[: -len(unit)]) * units[unit], 1)
    return None


def _percentiles(values):
    ordered = sorted(v for v in values if isinstance(v, int | float))
    if not ordered:
        return None
    return {
        f"p{p}": ordered[max(0, math.ceil(len(ordered) * p / 100) - 1)] for p in (50, 95, 99)
    } | {"max": ordered[-1], "count": len(ordered)}


def summarize_phases(samples, reports, timeline):
    """Summaries restricted to each phase's wall-clock window from the benchmark timeline."""
    phases = []
    for window in timeline:
        start, end = window["start_epoch"], window["end_epoch"]
        inside = [s for s in samples if start <= s.get("epoch", -1) < end]
        reported = [r for r in reports if start <= r.get("at_epoch", -1) < end]
        phases.append({"phase": window["phase"], "summary": summarize(inside, reported)})
    return phases


def summarize(samples, reports):
    def series(*path):
        values = []
        for entry in samples:
            value = entry
            for key in path:
                value = value.get(key) if isinstance(value, dict) else None
            values.append(value)
        return [v for v in values if v is not None]

    services = sorted({s for e in samples for s in e.get("containers", {}) if s != "error"})
    databases = [e["database"] for e in samples if "error" not in e.get("database", {"error": 1})]
    workers = [e["workers"] for e in samples if isinstance(e.get("workers"), list)]
    probe_failures = sum(
        1 for e in samples for p in e.get("probes", {}).values()
        if isinstance(p, dict) and p.get("status") != 200
    )  # fmt: skip
    summary = {
        "samples": len(samples),
        "containers": {
            service: {
                "cpu_percent": _percentiles(series("containers", service, "cpu_percent")),
                "memory_mib_max": max(series("containers", service, "memory_mib"), default=None),
            }
            for service in services
        },
        "gunicorn_workers": {
            "count_min": min((len(w) for w in workers), default=None),
            "count_max": max((len(w) for w in workers), default=None),
            "pids": sorted({p["pid"] for w in workers for p in w}),
            "cpu_percent_per_worker": _percentiles([p["cpu_percent"] for w in workers for p in w]),
            "rss_mib_max": max((p["rss_mib"] for w in workers for p in w), default=None),
        },
        "database": {
            "connections": _percentiles([d["connections"] for d in databases]),
            "active": _percentiles([d["active"] for d in databases]),
            "lock_waits_max": max((d["lock_waits"] for d in databases), default=None),
            "max_connections": databases[-1]["max_connections"] if databases else None,
        },
        "redis": {
            "used_memory_mib_max": max(series("redis", "used_memory_mib"), default=None),
            "ops_per_second": _percentiles(series("redis", "ops_per_second")),
            "connected_clients_max": max(series("redis", "connected_clients"), default=None),
        },
        "host": {
            "cpu_percent": _percentiles(series("host", "cpu_percent")),
            "available_mib_min": min(series("host", "available_mib"), default=None),
        },
        "probes_ms": {name: _percentiles(series("probes", name, "ms")) for name in ("me", "sites")},
        "probe_failures": probe_failures,
        "reports_during_ingestion": reports,
    }
    if len(databases) >= 2:
        first, last = databases[0], databases[-1]
        commits = last["xact_commit"] - first["xact_commit"]
        summary["database"] |= {
            "wal_generated_mib": round((last["wal_bytes"] - first["wal_bytes"]) / 1048576, 1),
            "database_growth_mib": round(
                (last["database_bytes"] - first["database_bytes"]) / 1048576, 1
            ),
            "telemetry_index_growth_mib": round(
                (last["telemetry_index_bytes"] - first["telemetry_index_bytes"]) / 1048576, 1
            ),
            "commits": commits,
        }
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--compose-file", type=Path, required=True)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--certificate", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--login-file", type=Path, required=True)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--organization", required=True)
    parser.add_argument("--report-request", type=Path, required=True)
    parser.add_argument("--report-after", type=float, nargs="+", default=[300])
    parser.add_argument("--timeline", type=Path, help="Phase windows written by the benchmark.")
    parser.add_argument("--interval", type=float, default=5)
    parser.add_argument("--stop-file", type=Path, required=True)
    parser.add_argument("--samples", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()
    if not args.project.startswith("common-ums-production-qual"):
        parser.error("The sampler only observes the disposable production qualification project.")
    Sampler(args).loop()


if __name__ == "__main__":
    main()
