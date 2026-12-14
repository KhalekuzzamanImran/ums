"""Read-only collection and durable batch delivery primitives."""

import asyncio
import hashlib
import json
import re
import shutil
import sqlite3
import ssl
import urllib.error
import urllib.request
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit
from uuid import UUID, uuid4


class BufferFull(Exception):
    pass


class RetryLater(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Adapter(Protocol):
    async def read(self, configuration: dict) -> list[dict]: ...


def collector_credential_file(path):
    """Load a mounted credential and bind subsequent reads to that collector."""
    path = Path(path)

    def read():
        with path.open(encoding="utf-8") as stream:
            raw = stream.read(4097)
        try:
            document = json.loads(raw) if len(raw) <= 4096 else None
            if not isinstance(document, dict) or document.keys() != {"collector", "token"}:
                raise ValueError
            token = document["token"]
            if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
                raise ValueError
            return UUID(document["collector"]), token
        except (ValueError, TypeError, AttributeError, RecursionError) as exc:
            raise ValueError("Invalid collector credential document.") from exc

    collector, _ = read()

    def current_token():
        identity, token = read()
        if identity != collector:
            raise ValueError("The credential belongs to a different collector.")
        return token

    return collector, current_token


class Buffer:
    def __init__(self, path, *, max_bytes=128 * 1024 * 1024, disk_reserve_bytes=64 * 1024**2):
        if type(max_bytes) is not int or max_bytes < 1:
            raise ValueError("The buffer capacity must be a positive byte count.")
        if type(disk_reserve_bytes) is not int or disk_reserve_bytes < 0:
            raise ValueError("The filesystem reserve must be a nonnegative byte count.")
        self.path = None if str(path) in {":memory:", ""} else Path(path).resolve()
        self.disk_reserve_bytes = disk_reserve_bytes
        self.connection = sqlite3.connect(path)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA synchronous=FULL")
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS pending (id TEXT PRIMARY KEY, body BLOB NOT NULL)"
        )
        # Batches the backend refused permanently are kept for operator diagnosis, never deleted.
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS quarantine (id TEXT PRIMARY KEY, body BLOB NOT NULL,"
            " status INTEGER NOT NULL, reason TEXT NOT NULL, quarantined_at TEXT NOT NULL)"
        )
        self.max_bytes = max_bytes
        self._initialize_accounting()

    def _initialize_accounting(self):
        # Upgrade existing databases in one write transaction. The trigger and
        # its row change are journaled together, including during abrupt exits.
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS buffer_usage "
                "(name TEXT PRIMARY KEY, batches INTEGER NOT NULL, bytes INTEGER NOT NULL)"
            )
            for name in ("pending", "quarantine"):
                if not self.connection.execute(
                    "SELECT 1 FROM buffer_usage WHERE name = ?", (name,)
                ).fetchone():
                    self.connection.execute(
                        f"INSERT INTO buffer_usage "
                        f"SELECT ?, COUNT(*), COALESCE(SUM(length(body)), 0) FROM {name}",
                        (name,),
                    )
                for event, change, row in (("INSERT", "+", "NEW"), ("DELETE", "-", "OLD")):
                    self.connection.execute(
                        f"CREATE TRIGGER IF NOT EXISTS {name}_usage_{event.lower()} "
                        f"AFTER {event} ON {name} BEGIN "
                        f"UPDATE buffer_usage SET batches = batches {change} 1, "
                        f"bytes = bytes {change} length({row}.body) WHERE name = '{name}'; END"
                    )

    def add(self, revision, observations):
        if not 1 <= len(observations) <= 500:
            raise ValueError("Expected 1 to 500 observations.")
        return self._store(dict(revision=revision, observations=observations))

    def add_groups(self, groups):
        identities = [str(UUID(group["assignment_id"])) for group in groups]
        if not groups or len(set(identities)) != len(groups):
            raise ValueError("Each assignment may occur once in a batch.")
        if any(not group["observations"] for group in groups) or sum(len(group["observations"]) for group in groups) > 500:
            raise ValueError("Expected 1 to 500 observations across nonempty groups.")
        return self._store({"groups": groups})

    def add_events(self, assignment_id, revision, events):
        if not 1 <= len(events) <= 100 or len({event["event_id"] for event in events}) != len(events):
            raise ValueError("Expected 1 to 100 uniquely identified events.")
        return self._store({"assignment_id": str(UUID(str(assignment_id))), "revision": revision,
                            "events": events})

    def _store(self, data):
        batch_id = str(uuid4())
        body = json.dumps(dict(batch_id=batch_id, **data),
                          allow_nan=False, separators=(",", ":")).encode()
        if len(body) > 512000:
            raise ValueError("Batch exceeds the bounded request size.")
        try:
            with self.connection:
                self.connection.execute("BEGIN IMMEDIATE")
                used = self.connection.execute("SELECT SUM(bytes) FROM buffer_usage").fetchone()[0]
                if used + len(body) > self.max_bytes:
                    raise BufferFull("The configured buffer capacity is exhausted.")
                if self.path and shutil.disk_usage(self.path.parent).free < self.disk_reserve_bytes + len(body):
                    raise BufferFull("The buffer filesystem has reached its free-space reserve.")
                self.connection.execute("INSERT INTO pending VALUES (?, ?)", (batch_id, body))
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode != sqlite3.SQLITE_FULL:
                raise
            raise BufferFull("The buffer filesystem is full.") from exc
        return batch_id

    def quarantine(self, batch_id, body, status, reason):
        from datetime import UTC, datetime

        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            deleted = self.connection.execute(
                "DELETE FROM pending WHERE id = ? AND body = ?", (batch_id, body)
            )
            if deleted.rowcount == 0:
                return
            self.connection.execute(
                "INSERT INTO quarantine VALUES (?, ?, ?, ?, ?)",
                (batch_id, body, int(status), str(reason)[:500], datetime.now(UTC).isoformat()),
            )

    def split_refused(self, batch_id, body, refused, status, reason):
        """Quarantine the groups of refused assignments; keep the rest pending in place.

        One transaction: the pending batch is replaced by a new batch holding only the
        accepted assignments' groups, at the same FIFO position, and the refused groups are
        kept in quarantine for diagnosis. Returns the new batch ID, or None when nothing is
        left to send. Nothing is changed if the batch is no longer pending.
        """
        from datetime import UTC, datetime

        data = json.loads(body)
        refused = {str(UUID(str(identity))) for identity in refused}
        kept = [group for group in data["groups"] if group["assignment_id"] not in refused]
        dropped = [group for group in data["groups"] if group["assignment_id"] in refused]
        if not dropped:
            raise ValueError("No group in this batch belongs to a refused assignment.")
        refused_body = json.dumps({"batch_id": batch_id, "groups": dropped},
                                  allow_nan=False, separators=(",", ":")).encode()
        replacement = None
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            row = self.connection.execute(
                "SELECT rowid FROM pending WHERE id = ? AND body = ?", (batch_id, body)
            ).fetchone()
            if row is None:
                return None
            self.connection.execute("DELETE FROM pending WHERE rowid = ?", (row[0],))
            self.connection.execute(
                "INSERT INTO quarantine VALUES (?, ?, ?, ?, ?)",
                (batch_id, refused_body, int(status), str(reason)[:500], datetime.now(UTC).isoformat()),
            )
            if kept:
                replacement = str(uuid4())
                kept_body = json.dumps({"batch_id": replacement, "groups": kept},
                                       allow_nan=False, separators=(",", ":")).encode()
                self.connection.execute(
                    "INSERT INTO pending (rowid, id, body) VALUES (?, ?, ?)", (row[0], replacement, kept_body)
                )
        return replacement

    def stats(self):
        usage = {name: (count, size) for name, count, size in self.connection.execute(
            "SELECT name, batches, bytes FROM buffer_usage"
        )}
        pending, pending_bytes = usage["pending"]
        quarantined, quarantined_bytes = usage["quarantine"]
        used = pending_bytes + quarantined_bytes
        available = shutil.disk_usage(self.path.parent).free if self.path else None
        remaining = max(0, self.max_bytes - used)
        if available is not None:
            remaining = min(remaining, max(0, available - self.disk_reserve_bytes))
        return {
            "pending_batches": pending, "pending_bytes": pending_bytes,
            "quarantined_batches": quarantined, "quarantined_bytes": quarantined_bytes,
            "max_bytes": self.max_bytes, "remaining_bytes": remaining,
            "utilization": used / self.max_bytes, "filesystem_free_bytes": available,
            "capacity_state": "FULL" if not remaining else ("LOW" if remaining <= self.max_bytes / 10 else "OK"),
        }

    def first(self):
        return self.connection.execute("SELECT id, body FROM pending ORDER BY rowid LIMIT 1").fetchone()

    def confirm(self, batch_id, body, receipt):
        data = json.loads(body)
        if "events" in data:
            if (receipt.get("accepted") != len(data["events"])
                    or len(receipt.get("events") or ()) != len(data["events"])):
                raise ValueError("Receipt does not prove event delivery.")
            with self.connection:
                self.connection.execute("DELETE FROM pending WHERE id = ? AND body = ?", (batch_id, body))
            return
        count = (sum(len(group["observations"]) for group in data["groups"])
                 if "groups" in data else len(data["observations"]))
        if (receipt.get("batch_id") != batch_id or receipt.get("accepted") != count
            or receipt.get("rejected") != 0
            or any(type(receipt.get(key)) is not int or receipt[key] < 0 for key in ("inserted", "duplicates"))
            or receipt["inserted"] + receipt["duplicates"] != count):
            raise ValueError("Receipt does not prove batch completion.")
        with self.connection:
            self.connection.execute("DELETE FROM pending WHERE id = ? AND body = ?", (batch_id, body))


class Client:
    def __init__(self, base_url, collector_id, credential, *, ca_file=None, experimental_v2=False):
        parsed = urlsplit(base_url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("A trusted HTTPS endpoint is required.")
        self.origin = base_url.rstrip("/")
        self.collector_id = UUID(str(collector_id))
        self.experimental_v2 = experimental_v2
        self.credential = credential
        self.opener = urllib.request.build_opener(
            NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=ca_file))
        )

    def _call(self, route, body=None, *, version=1):
        if version == 2 and not self.experimental_v2:
            raise ValueError("Experimental v2 is disabled.")
        root = f"{self.origin}/api/v1/edge/v{version}/{self.collector_id}/"
        request = urllib.request.Request(
            root + route, data=body,
            headers={"Authorization": f"Edge {self.credential()}", "Content-Type": "application/json"},
        )
        try:
            with self.opener.open(request, timeout=10) as result:
                content = result.read(2_000_001)
                if len(content) > 2_000_000:
                    raise ValueError("Response exceeded the read limit.")
                return json.loads(content) if content else None
        except urllib.error.HTTPError as exc:
            if exc.code in {429, 503}:
                delay = exc.headers.get("Retry-After", "2")
                raise RetryLater(int(delay) if delay.isdecimal() else 2) from exc
            raise

    async def configuration(self):
        config = await asyncio.to_thread(self._call, "configuration/")
        if config.get("version") != 1 or config.get("read_only") is not True or type(config.get("revision")) is not int:
            raise ValueError("Unsupported collector configuration.")
        return config

    async def acknowledge(self, config):
        await asyncio.to_thread(self._call, "acknowledgment/", json.dumps({"revision": config["revision"]}).encode())

    async def assignment_configuration(self, assignment_id):
        assignment_id = str(UUID(str(assignment_id)))
        route = f"assignments/{assignment_id}/configuration/"
        try:
            config = await asyncio.to_thread(self._call, route, version=2)
        except urllib.error.HTTPError as exc:
            # The BACnet route answers 409 for Modbus, SNMP and MQTT assignments.
            if exc.code != 409:
                raise
            route = f"assignments/{assignment_id}/protocol-configuration/"
            config = await asyncio.to_thread(self._call, route, version=2)
        validate_v2_checksum(config)
        if config.get("version") != 2 or config.get("read_only") is not True or config.get("assignment_id") != assignment_id:
            raise ValueError("Response is not the requested read-only assignment.")
        return config

    async def acknowledge_assignment(self, config):
        validate_v2_checksum(config)
        assignment = UUID(config["assignment_id"])
        body = json.dumps({"revision": config["revision"], "checksum": config["checksum"]}).encode()
        await asyncio.to_thread(self._call, f"assignments/{assignment}/acknowledgment/", body, version=2)

    async def flush_one(self, buffer):
        row = buffer.first()
        if row is None:
            return False
        batch_id, body = row
        data = json.loads(body)
        if "events" in data:
            route = f"assignments/{UUID(data['assignment_id'])}/events/"
            request = json.dumps({"revision": data["revision"], "events": data["events"]}).encode()
            receipt = await asyncio.to_thread(self._call, route, request, version=2)
            buffer.confirm(batch_id, body, receipt)
            return True
        version = 2 if "groups" in data else 1
        receipt = await asyncio.to_thread(self._call, "batches/", body, version=version)
        buffer.confirm(batch_id, body, receipt)
        return True


def validate_v2_checksum(configuration):
    expected = configuration.get("checksum")
    content = {key: value for key, value in configuration.items() if key != "checksum"}
    canonical = json.dumps(content, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    if expected != hashlib.sha256(canonical.encode("ascii")).hexdigest():
        raise ValueError("Configuration checksum mismatch.")
