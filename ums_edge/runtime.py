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
        self.max_bytes = max_bytes

    def add(self, revision, observations):
        if not 1 <= len(observations) <= 500:
            raise ValueError("Expected 1 to 500 observations.")
        batch_id = str(uuid4())
        body = json.dumps(dict(batch_id=batch_id, revision=revision, observations=observations),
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

    def first(self):
        return self.connection.execute("SELECT id, body FROM pending ORDER BY rowid LIMIT 1").fetchone()

    def confirm(self, batch_id, body, receipt):
        count = len(json.loads(body)["observations"])
        if (receipt.get("batch_id") != batch_id or receipt.get("accepted") != count
            or receipt.get("rejected") != 0
            or any(type(receipt.get(key)) is not int or receipt[key] < 0 for key in ("inserted", "duplicates"))
            or receipt["inserted"] + receipt["duplicates"] != count):
            raise ValueError("Receipt does not prove batch completion.")
        with self.connection:
            self.connection.execute("DELETE FROM pending WHERE id = ? AND body = ?", (batch_id, body))


class Client:
    def __init__(self, base_url, collector_id, credential, *, ca_file=None):
        parsed = urlsplit(base_url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("A trusted HTTPS endpoint is required.")
        self.root = f"{base_url.rstrip('/')}/api/v1/edge/v1/{UUID(str(collector_id))}/"
        self.credential = credential
        self.opener = urllib.request.build_opener(
            NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=ca_file))
        )

    def _call(self, route, body=None):
        request = urllib.request.Request(
            self.root + route, data=body,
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

    async def flush_one(self, buffer):
        row = buffer.first()
        if row is None:
            return False
        batch_id, body = row
        receipt = await asyncio.to_thread(self._call, "batches/", body)
        buffer.confirm(batch_id, body, receipt)
        return True


def validate_v2_checksum(configuration):
    expected = configuration.get("checksum")
    content = {key: value for key, value in configuration.items() if key != "checksum"}
    canonical = json.dumps(content, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    if expected != hashlib.sha256(canonical.encode("ascii")).hexdigest():
        raise ValueError("Configuration checksum mismatch.")
