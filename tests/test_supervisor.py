"""Multi-controller supervision with real BACnet adapters against loopback UDP simulators.

The backend is a local stand-in that serves checksummed v2 documents in the backend's
published shape and records acknowledgments and batches. Wire-level v2 qualification
against the real backend is a separate (pending) step.
"""

import asyncio
import hashlib
import io
import json
import struct
import unittest
import urllib.error
from uuid import uuid4

try:
    from tests.test_bacnet import ack
except ImportError:  # discovered with -s tests
    from test_bacnet import ack
from ums_edge.bacnet import BACnetIP
from ums_edge.runtime import Buffer, Client, RetryLater
from ums_edge.supervisor import Supervisor, Unsupported, adapter_configuration


def _document(assignment_id, revision, port, *, value_points=1, interval=1, **extra):
    document = {
        "version": 2, "revision": revision, "assignment_id": assignment_id, "controller_id": str(uuid4()),
        "host": "127.0.0.1", "port": port, "instance": 1001, "network": None, "timeout_ms": 500,
        "interval_seconds": interval, "retries": 0, "bulk_read": False, "read_only": True,
        "points": [{"id": str(uuid4()), "metric_id": 1, "object_type": 0, "object_instance": index,
                    "property_identifier": 85, "name": f"P{index}", "kind": "NUMERIC", "scale": "1",
                    "offset": "0"} for index in range(value_points)],
    } | extra
    canonical = json.dumps(document, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return document | {"checksum": hashlib.sha256(canonical.encode("ascii")).hexdigest()}


def _http_error(code):
    return urllib.error.HTTPError("https://backend.test/", code, "refused", {}, io.BytesIO())


class Backend(Client):
    """Real Client logic (checksums, receipt validation) over an in-memory transport."""

    def __init__(self):
        super().__init__("https://backend.test", uuid4(), lambda: "fixture-only", experimental_v2=True)
        self.documents, self.acknowledged, self.batches = {}, [], []
        self.batch_failures = []  # exceptions raised by the next batch submissions
        self.refused = set()

    def _call(self, route, body=None, *, version=1):
        parts = route.strip("/").split("/")
        if parts[0] == "assignments":
            assignment = parts[1]
            if assignment in self.refused:
                raise _http_error(403)
            if parts[2] == "configuration":
                return self.documents[assignment]
            self.acknowledged.append((assignment, json.loads(body)["revision"]))
            return None
        if self.batch_failures:
            raise self.batch_failures.pop(0)
        data = json.loads(body)
        self.batches.append(data)
        count = sum(len(group["observations"]) for group in data["groups"])
        return {"batch_id": data["batch_id"], "accepted": count, "rejected": 0, "inserted": count, "duplicates": 0}


class SupervisorTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.buffer = Buffer(":memory:")
        self.addCleanup(self.buffer.connection.close)
        self.backend = Backend()

    async def device(self, value=21.5, silent=False):
        loop = asyncio.get_running_loop()
        requests = []

        class Device(asyncio.DatagramProtocol):
            def connection_made(self, transport):
                self.transport = transport

            def datagram_received(self, data, address):
                requests.append(data)
                if not silent:
                    self.transport.sendto(ack(data[8], b"\x44" + struct.pack(">f", value)), address)

        transport, _ = await loop.create_datagram_endpoint(Device, local_addr=("127.0.0.1", 0))
        self.addCleanup(transport.close)
        return transport.get_extra_info("sockname")[1], requests

    def supervisor(self, **options):
        supervisor = Supervisor(self.backend, self.buffer, {"BACNET_IP": BACnetIP()}, refresh_seconds=3600,
                                jitter=lambda: 0, **options)
        self.addAsyncCleanup(supervisor.shutdown)
        return supervisor

    async def wait_for(self, predicate, timeout=5):
        for _ in range(int(timeout / 0.02)):
            if predicate():
                return True
            await asyncio.sleep(0.02)
        return False

    def groups(self):
        return [group for batch in self.backend.batches for group in batch["groups"]]

    async def test_independent_assignments_isolate_failures_and_deliver_grouped_batches(self):
        healthy_port, _ = await self.device(18.0)
        silent_port, _ = await self.device(silent=True)
        healthy, failing = str(uuid4()), str(uuid4())
        self.backend.documents = {healthy: _document(healthy, 3, healthy_port, value_points=2),
                                  failing: _document(failing, 4, silent_port)}
        supervisor = self.supervisor()
        await supervisor.reconcile([healthy, failing])
        self.assertEqual(sorted(self.backend.acknowledged), sorted([(healthy, 3), (failing, 4)]))
        self.assertTrue(await self.wait_for(lambda: supervisor.health[healthy].observations >= 4))
        self.assertTrue(await self.wait_for(lambda: supervisor.health[failing].state == "FAILING"))
        self.assertGreater(await supervisor.send_pending(), 0)
        groups = self.groups()
        self.assertTrue(groups and all(g["assignment_id"] == healthy and g["revision"] == 3 for g in groups))
        self.assertEqual({o["value"] for g in groups for o in g["observations"]}, {18.0})
        self.assertEqual(supervisor.health[healthy].state, "RUNNING")
        report = supervisor.report()
        self.assertEqual(report["buffer"]["pending_batches"], 0)
        self.assertIn("TimeoutError", report["assignments"][failing]["last_error"])

    async def test_replacement_is_atomic_and_unsupported_revisions_are_not_acknowledged(self):
        first_port, _ = await self.device(10.0)
        second_port, _ = await self.device(20.0)
        assignment = str(uuid4())
        self.backend.documents[assignment] = _document(assignment, 1, first_port)
        supervisor = self.supervisor()
        await supervisor.reconcile([assignment])
        self.assertTrue(await self.wait_for(lambda: supervisor.health[assignment].observations >= 1))
        # A routed network cannot be honored: not acknowledged, revision 1 keeps running.
        self.backend.documents[assignment] = _document(assignment, 2, second_port, network=7)
        await supervisor.reconcile([assignment])
        self.assertEqual(self.backend.acknowledged, [(assignment, 1)])
        self.assertEqual(supervisor.health[assignment].revision, 1)
        self.assertIn("Routed", supervisor.health[assignment].last_error)
        # A tampered checksum is rejected by the client before any translation.
        tampered = _document(assignment, 3, second_port)
        self.backend.documents[assignment] = tampered | {"port": first_port}
        await supervisor.reconcile([assignment])
        self.assertIn("ValueError", supervisor.health[assignment].last_error)
        self.assertEqual(supervisor.health[assignment].revision, 1)
        # A valid revision replaces the schedule; later groups are pinned to it.
        self.backend.documents[assignment] = _document(assignment, 4, second_port)
        await supervisor.reconcile([assignment])
        self.assertEqual(self.backend.acknowledged, [(assignment, 1), (assignment, 4)])
        await supervisor.send_pending()
        self.backend.batches.clear()
        self.assertTrue(await self.wait_for(lambda: self.buffer.first() is not None))
        await supervisor.send_pending()
        self.assertEqual({(g["revision"], g["observations"][0]["value"]) for g in self.groups()}, {(4, 20.0)})

    async def test_selective_removal_retirement_and_graceful_shutdown_keep_buffered_data(self):
        port, _ = await self.device(5.0)
        kept, removed, retired = (str(uuid4()) for _ in range(3))
        for identifier in (kept, removed, retired):
            self.backend.documents[identifier] = _document(identifier, 1, port)
        supervisor = self.supervisor()
        await supervisor.reconcile([kept, removed, retired])
        self.assertTrue(await self.wait_for(lambda: all(h.observations for h in supervisor.health.values())))
        self.backend.refused.add(retired)
        await supervisor.reconcile([kept, retired])
        self.assertEqual(supervisor.health[removed].state, "STOPPED")
        self.assertEqual(supervisor.health[retired].state, "RETIRED")
        self.assertEqual(set(supervisor.running), {kept})
        pending = self.buffer.stats()["pending_batches"]
        self.assertGreater(pending, 0)
        await supervisor.shutdown()
        self.assertEqual(supervisor.health[kept].state, "STOPPED")
        self.assertGreaterEqual(self.buffer.stats()["pending_batches"], pending)  # nothing was discarded

    async def test_sender_backs_off_quarantines_rejections_and_fails_closed_on_refusal(self):
        delays = []

        async def record(delay):
            delays.append(delay)

        supervisor = self.supervisor(sleep=record)
        assignment = str(uuid4())
        for value in (1, 2, 3, 4):
            self.buffer.add_groups([{"assignment_id": assignment, "revision": 1, "observations": [{"value": value}]}])
        self.backend.batch_failures = [RetryLater(7), urllib.error.URLError("offline"), _http_error(400)]
        self.assertEqual(await supervisor.send_pending(), 3)
        self.assertEqual(delays[:2], [7, 4])  # Retry-After honored, then exponential backoff
        self.assertEqual(self.buffer.stats()["quarantined_batches"], 1)
        self.assertEqual([g["observations"][0]["value"] for g in self.groups()], [2, 3, 4])
        self.buffer.add_groups([{"assignment_id": assignment, "revision": 1, "observations": [{"value": 5}]}])
        self.backend.batch_failures = [_http_error(403)]
        self.assertEqual(await supervisor.send_pending(), 0)
        self.assertEqual(supervisor.sender["state"], "REFUSED")
        self.assertEqual(self.buffer.stats()["pending_batches"], 1)

    async def test_per_endpoint_concurrency_serializes_reads_of_one_controller(self):
        port, _ = await self.device(1.0)
        active, peak = 0, 0

        class Counting(BACnetIP):
            async def read(self, configuration):
                nonlocal active, peak
                active += 1
                peak = max(peak, active)
                try:
                    await asyncio.sleep(0.05)
                    return await super().read(configuration)
                finally:
                    active -= 1

        identifiers = [str(uuid4()) for _ in range(3)]
        for identifier in identifiers:
            self.backend.documents[identifier] = _document(identifier, 1, port)
        supervisor = Supervisor(self.backend, self.buffer, {"BACNET_IP": Counting()}, jitter=lambda: 0)
        self.addAsyncCleanup(supervisor.shutdown)
        await supervisor.reconcile(identifiers)
        self.assertTrue(await self.wait_for(lambda: all(supervisor.health[i].observations for i in identifiers)))
        self.assertEqual(peak, 1)

    def test_translation_and_v2_gate(self):
        document = _document(str(uuid4()), 1, 47808)
        configuration, interval = adapter_configuration(document)
        self.assertEqual((configuration["timeout_seconds"], interval), (0.5, 1))
        self.assertEqual(configuration["points"][0]["object_type"], "analog-input")
        for bad in ({"read_only": False}, {"protocol": "MODBUS_TCP"}, {"timeout_ms": 5}):
            with self.assertRaises(Unsupported):
                adapter_configuration(document | bad)
        writing = json.loads(json.dumps(document))
        writing["points"][0]["property_identifier"] = 87  # priority-array is not a measurement
        with self.assertRaises(Unsupported):
            adapter_configuration(writing)
        with self.assertRaisesRegex(ValueError, "experimental v2"):
            Supervisor(Client("https://backend.test", uuid4(), lambda: "x"), None, {})


if __name__ == "__main__":
    unittest.main()
