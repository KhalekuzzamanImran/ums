"""Multi-controller supervisor for the experimental v2 assignment contract.

Each provisioned assignment is supervised independently:

- its configuration is retrieved, checksum-validated (``Client``), translated into
  an adapter configuration and validated *before* it is acknowledged; a document the
  collector cannot honor is never acknowledged and never replaces a running one;
- replacement is atomic: the running schedule keeps its previous revision until the
  new one has been translated, validated and acknowledged;
- schedules run independently, with per-endpoint concurrency limits, so a slow or
  failing controller cannot stall the others;
- observations are buffered durably as single-assignment groups pinned to the
  revision they were collected under;
- a single sender drains the buffer FIFO, honoring 429/503 ``Retry-After`` with
  bounded exponential backoff and jitter. Permanently rejected batches are moved to
  quarantine (kept for diagnosis). 401/403 on submission stops sending and keeps
  every pending batch (fail closed for revoked credentials).
- an assignment whose configuration answers 403/404 is retired: collection stops,
  buffered data stays on disk.

The backend v2 contract is still pending database qualification, so this module is
only usable with ``Client(experimental_v2=True)``. v1 single-controller collection
remains in ``collector.run``.
"""

import asyncio
import json
import logging
import random
import urllib.error
from dataclasses import dataclass, field
from datetime import UTC, datetime

from . import publication
from .runtime import BufferFull, RetryLater

logger = logging.getLogger(__name__)

BACNET_TYPES = {0: "analog-input", 1: "analog-output", 2: "analog-value", 3: "binary-input",
                4: "binary-output", 5: "binary-value", 13: "multi-state-input", 19: "multi-state-value"}
PRESENT_VALUE = 85


Unsupported = publication.Unsupported


def protocol_configuration(document):
    """Backend-published Modbus, SNMP or MQTT assignment: (configuration, interval, transform)."""
    return publication.protocol_configuration(document)


def adapter_configuration(document):
    """Translate a backend v2 BACnet publication into the edge adapter's configuration."""
    if document.get("read_only") is not True or document.get("version") != 2:
        raise Unsupported("Only read-only v2 publications are supported.")
    protocol = document.get("protocol", "BACNET_IP")
    if protocol != "BACNET_IP":
        configuration, interval, _ = protocol_configuration(document)
        return configuration, interval
    if document.get("network") not in (None, 0):
        raise Unsupported("Routed BACnet networks are not supported by this collector.")
    timeout_ms, interval = document.get("timeout_ms"), document.get("interval_seconds")
    if type(timeout_ms) is not int or not 100 <= timeout_ms <= 60000:
        raise Unsupported("Invalid controller timeout.")
    if type(interval) is not int or not 1 <= interval <= 86400:
        raise Unsupported("Invalid collection interval.")
    points = []
    for point in document.get("points") or []:
        if point.get("property_identifier") != PRESENT_VALUE or point.get("object_type") not in BACNET_TYPES:
            raise Unsupported("Only present-value reads of supported object types are possible.")
        points.append({"id": point["id"], "object_type": BACNET_TYPES[point["object_type"]],
                       "instance": point["object_instance"]})
    if not 1 <= len(points) <= 255:
        raise Unsupported("Expected 1 to 255 points.")
    return {
        "protocol": "BACNET_IP", "read_only": True, "host": document["host"], "port": document["port"],
        "timeout_seconds": timeout_ms / 1000, "points": points,
    }, interval


@dataclass
class AssignmentHealth:
    assignment_id: str
    state: str = "STARTING"  # STARTING, RUNNING, FAILING, REFUSED, RETIRED, STOPPED
    revision: int | None = None
    checksum: str | None = None
    last_success_at: str | None = None
    last_error: str | None = None
    consecutive_failures: int = 0
    observations: int = 0


@dataclass
class _Running:
    document: dict
    configuration: dict
    interval: int
    transform: object = None
    task: asyncio.Task | None = None
    health: AssignmentHealth = field(default=None)


class Supervisor:
    def __init__(self, client, buffer, adapters, *, endpoint_concurrency=1, refresh_seconds=300,
                 sleep=asyncio.sleep, jitter=random.random):
        if not getattr(client, "experimental_v2", False):
            raise ValueError("The multi-controller supervisor requires the experimental v2 client.")
        self.client, self.buffer, self.adapters = client, buffer, adapters  # adapters: protocol -> adapter
        self.endpoint_concurrency = endpoint_concurrency
        self.refresh_seconds = refresh_seconds
        self.sleep, self.jitter = sleep, jitter
        self.running: dict[str, _Running] = {}
        self.health: dict[str, AssignmentHealth] = {}
        self.sender = {"state": "IDLE", "last_error": None, "sent": 0, "quarantined": 0}
        self._endpoints: dict[tuple, asyncio.Semaphore] = {}
        self._stop = asyncio.Event()
        self._sender_task = None
        self._buffer_lock = asyncio.Lock()

    # Configuration --------------------------------------------------------------

    async def apply(self, assignment_id):
        """Fetch, validate and acknowledge one assignment; replace its schedule atomically."""
        assignment_id = str(assignment_id)
        health = self.health.setdefault(assignment_id, AssignmentHealth(assignment_id))
        try:
            document = await self.client.assignment_configuration(assignment_id)
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 404):
                await self._retire(assignment_id, f"Configuration refused ({exc.code}).")
                return False
            raise
        current = self.running.get(assignment_id)
        if current and (current.document["revision"], current.document["checksum"]) == (
            document["revision"], document["checksum"]
        ):
            return False
        try:
            transform = None
            if document.get("protocol", "BACNET_IP") == "BACNET_IP":
                configuration, interval = adapter_configuration(document)
            else:
                configuration, interval, transform = protocol_configuration(document)
            if configuration["protocol"] not in self.adapters:
                raise Unsupported("No adapter is installed for this protocol.")
        except (Unsupported, KeyError, TypeError) as exc:
            # Not acknowledged: the backend keeps the previous acknowledged revision current.
            health.state, health.last_error = ("RUNNING" if current else "REFUSED"), f"Refused revision: {exc}"
            return False
        await self.client.acknowledge_assignment(document)
        replacement = _Running(document, configuration, interval, transform, health=health)
        if current and current.task:
            current.task.cancel()
            await asyncio.gather(current.task, return_exceptions=True)
        self.running[assignment_id] = replacement
        health.state, health.revision, health.checksum = "RUNNING", document["revision"], document["checksum"]
        health.last_error = None
        replacement.task = asyncio.create_task(self._schedule(assignment_id, replacement))
        return True

    async def reconcile(self, assignment_ids):
        """Selective replacement and removal: run exactly the provisioned assignments."""
        desired = {str(identifier) for identifier in assignment_ids}
        for removed in set(self.running) - desired:
            await self._stop_assignment(removed, "STOPPED")
        results = await asyncio.gather(*(self.apply(identifier) for identifier in sorted(desired)),
                                       return_exceptions=True)
        for identifier, result in zip(sorted(desired), results, strict=True):
            if isinstance(result, BaseException):
                health = self.health[identifier]
                health.last_error = f"Configuration retrieval failed: {type(result).__name__}"
                if identifier not in self.running:
                    health.state = "FAILING"
        return results

    async def _retire(self, assignment_id, reason):
        await self._stop_assignment(assignment_id, "RETIRED")
        self.health[assignment_id].last_error = reason

    async def _stop_assignment(self, assignment_id, state):
        running = self.running.pop(assignment_id, None)
        if running and running.task:
            running.task.cancel()
            await asyncio.gather(running.task, return_exceptions=True)
        self.health.setdefault(assignment_id, AssignmentHealth(assignment_id)).state = state

    # Collection -----------------------------------------------------------------

    def _endpoint(self, configuration):
        key = (configuration["protocol"], configuration["host"], configuration["port"])
        return self._endpoints.setdefault(key, asyncio.Semaphore(self.endpoint_concurrency))

    async def _schedule(self, assignment_id, running):
        adapter = self.adapters[running.configuration["protocol"]]
        health = running.health
        while not self._stop.is_set():
            delay = running.interval
            try:
                async with self._endpoint(running.configuration):
                    rows = await adapter.read(running.configuration)
                if running.transform is not None:
                    rows = running.transform(rows)
                count = len(rows)
                async with self._buffer_lock:
                    if running.configuration.get("events"):
                        for start in range(0, len(rows), 100):
                            self.buffer.add_events(
                                assignment_id, running.document["revision"], rows[start:start + 100]
                            )
                        rows = ()
                    for start in range(0, len(rows), 500):
                        self.buffer.add_groups([{
                            "assignment_id": assignment_id,
                            "revision": running.document["revision"],
                            "observations": rows[start:start + 500],
                        }])
                health.observations += count
                health.consecutive_failures, health.last_error = 0, None
                health.state, health.last_success_at = "RUNNING", datetime.now(UTC).isoformat()
            except asyncio.CancelledError:
                raise
            except BufferFull as exc:
                health.state, health.last_error = "FAILING", f"{exc} Pending batches retained."
            except Exception as exc:  # isolate this controller; others keep running
                health.consecutive_failures += 1
                health.state, health.last_error = "FAILING", f"{type(exc).__name__}: {exc}"[:300]
                delay = min(running.interval * 2 ** min(health.consecutive_failures, 5), 900)
            await self.sleep(delay)

    # Delivery -------------------------------------------------------------------

    async def send_pending(self, max_batches=64):
        """Drain buffered batches in FIFO order. Returns the number confirmed."""
        sent = 0
        failures = 0
        while sent < max_batches and not self._stop.is_set():
            row = self.buffer.first()
            if row is None:
                self.sender["state"] = "IDLE"
                return sent
            batch_id, body = row
            try:
                if not await self.client.flush_one(self.buffer):
                    return sent
                sent += 1
                failures = 0
                self.sender.update(state="SENDING", last_error=None, sent=self.sender["sent"] + 1)
            except RetryLater as exc:
                failures += 1
                wait = max(exc.args[0], min(300, 2 ** failures)) + self.jitter()
                self.sender.update(state="BACKOFF", last_error=f"Server asked to retry after {exc.args[0]}s")
                await self.sleep(wait)
            except urllib.error.HTTPError as exc:
                if exc.code == 403 and await self._separate_refused(batch_id, body):
                    continue
                if exc.code in (401, 403):
                    self.sender.update(state="REFUSED", last_error="Credential or assignment refused; batches kept.")
                    return sent
                if exc.code in (400, 409, 413, 422):
                    self.buffer.quarantine(batch_id, body, exc.code, exc.reason)
                    self.sender["quarantined"] += 1
                    continue
                raise
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                failures += 1
                self.sender.update(state="BACKOFF", last_error=type(exc).__name__)
                await self.sleep(min(300, 2 ** failures) + self.jitter())
            except ValueError as exc:  # incomplete receipt: keep the batch and retry later
                failures += 1
                self.sender.update(state="BACKOFF", last_error=str(exc))
                await self.sleep(min(300, 2 ** failures) + self.jitter())
        return sent

    async def _assignment_refused(self, assignment_id):
        """True if the backend refuses this assignment, False if it serves it, None if unknown."""
        try:
            await self.client.assignment_configuration(assignment_id)
        except urllib.error.HTTPError as exc:
            return True if exc.code in (403, 404) else None
        except Exception:  # noqa: BLE001 - any other outcome leaves it undecided (fail closed)
            return None
        return False

    async def _separate_refused(self, batch_id, body):
        """Keep one de-entitled or removed assignment from blocking every other one.

        A 403 on a batch means either the collector credential is refused (stop sending,
        keep everything) or an assignment in the batch is no longer served (for example a
        removed protocol entitlement). The configuration route tells them apart: only when
        the backend still serves at least one assignment, so the credential is accepted, are
        the refused assignments' groups quarantined (kept for diagnosis) and their
        collection retired. Anything undecided falls back to the fail-closed refusal.
        """
        data = json.loads(body)
        if "groups" in data:
            identities = [group["assignment_id"] for group in data["groups"]]
        elif "events" in data:
            identities = [data["assignment_id"]]
        else:
            return False
        outcomes = {identity: await self._assignment_refused(identity) for identity in identities}
        if None in outcomes.values():
            return False
        refused = [identity for identity, outcome in outcomes.items() if outcome]
        if not refused:
            return False
        if len(refused) == len(identities):
            # Prove the credential is still accepted with an assignment outside this batch.
            others = [identity for identity in self.running if identity not in outcomes]
            if not others or await self._assignment_refused(others[0]) is not False:
                return False
        reason = "Assignment no longer served by the backend; groups kept for diagnosis."
        if "groups" in data and len(refused) < len(identities):
            self.buffer.split_refused(batch_id, body, refused, 403, reason)
        else:
            self.buffer.quarantine(batch_id, body, 403, reason)
        self.sender["quarantined"] += 1
        for identity in refused:
            await self._retire(identity, "Configuration refused (403).")
        return True

    async def _send_forever(self, interval):
        while not self._stop.is_set():
            await self.send_pending()
            if self.sender["state"] == "REFUSED":
                return
            await self.sleep(interval)

    # Lifecycle ------------------------------------------------------------------

    async def run(self, assignment_ids, *, send_interval=5):
        await self.reconcile(assignment_ids)
        self._sender_task = asyncio.create_task(self._send_forever(send_interval))
        try:
            while not self._stop.is_set():
                try:
                    await asyncio.wait_for(self._stop.wait(), self.refresh_seconds)
                except TimeoutError:
                    await self.reconcile(assignment_ids)
        finally:
            await self.shutdown()

    def stop(self):
        self._stop.set()

    async def shutdown(self):
        """Graceful: stop schedules and the sender; buffered batches stay on disk."""
        self._stop.set()
        tasks = [running.task for running in self.running.values() if running.task]
        if self._sender_task:
            tasks.append(self._sender_task)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for identifier in list(self.running):
            self.health[identifier].state = "STOPPED"
        self.running.clear()

    def report(self):
        return {
            "assignments": {key: vars(value).copy() for key, value in self.health.items()},
            "sender": dict(self.sender),
            "buffer": self.buffer.stats(),
        }
