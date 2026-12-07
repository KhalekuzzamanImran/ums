"""Read-only collection and durable batch delivery primitives."""

import asyncio
import hashlib
import json
import sqlite3
import ssl
import urllib.error
import urllib.request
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


class Buffer:
    def __init__(self, path, *, max_bytes=128 * 1024 * 1024):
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

    def _store(self, data):
        batch_id = str(uuid4())
        body = json.dumps(dict(batch_id=batch_id, **data),
                          allow_nan=False, separators=(",", ":")).encode()
        if len(body) > 512000:
            raise ValueError("Batch exceeds the bounded request size.")
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            used = self.connection.execute("SELECT COALESCE(SUM(length(body)), 0) FROM pending").fetchone()[0]
            if used + len(body) > self.max_bytes:
                raise BufferFull("Pending batches retained. Collection must pause.")
            self.connection.execute("INSERT INTO pending VALUES (?, ?)", (batch_id, body))
        return batch_id

    def quarantine(self, batch_id, body, status, reason):
        from datetime import UTC, datetime

        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            self.connection.execute(
                "INSERT OR REPLACE INTO quarantine VALUES (?, ?, ?, ?, ?)",
                (batch_id, body, int(status), str(reason)[:500], datetime.now(UTC).isoformat()),
            )
            self.connection.execute("DELETE FROM pending WHERE id = ? AND body = ?", (batch_id, body))

    def stats(self):
        pending, used = self.connection.execute(
            "SELECT COUNT(*), COALESCE(SUM(length(body)), 0) FROM pending"
        ).fetchone()
        quarantined = self.connection.execute("SELECT COUNT(*) FROM quarantine").fetchone()[0]
        return {"pending_batches": pending, "pending_bytes": used, "max_bytes": self.max_bytes,
                "quarantined_batches": quarantined}

    def first(self):
        return self.connection.execute("SELECT id, body FROM pending ORDER BY rowid LIMIT 1").fetchone()

    def confirm(self, batch_id, body, receipt):
        data = json.loads(body)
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
        version = 2 if "groups" in json.loads(body) else 1
        receipt = await asyncio.to_thread(self._call, "batches/", body, version=version)
        buffer.confirm(batch_id, body, receipt)
        return True


def validate_v2_checksum(configuration):
    expected = configuration.get("checksum")
    content = {key: value for key, value in configuration.items() if key != "checksum"}
    canonical = json.dumps(content, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    if expected != hashlib.sha256(canonical.encode("ascii")).hexdigest():
        raise ValueError("Configuration checksum mismatch.")
