"""A refused assignment never blocks the others; a refused credential still stops everything."""

import io
import json
import unittest
import urllib.error
from uuid import uuid4

from ums_edge.runtime import Buffer
from ums_edge.supervisor import Supervisor

from tests.test_publication import StandIn


def _refusal(code=403):
    return urllib.error.HTTPError("https://backend.test/", code, "refused", {}, io.BytesIO())


class Backend(StandIn):
    """Refuses batches containing a de-entitled assignment, as the backend does (403)."""

    def __init__(self):
        super().__init__()
        self.refused, self.credential_refused = set(), False

    def _call(self, route, body=None, *, version=1):
        parts = route.strip("/").split("/")
        if self.credential_refused:
            raise _refusal()
        if parts[0] == "assignments" and parts[2] == "protocol-configuration" and parts[1] in self.refused:
            raise _refusal()
        if parts[0] == "batches" and any(g["assignment_id"] in self.refused for g in json.loads(body)["groups"]):
            raise _refusal()
        return super()._call(route, body, version=version)


def _group(assignment_id, value):
    return {"assignment_id": assignment_id, "revision": 1, "observations": [
        {"point_id": str(uuid4()), "observed_at": "2026-12-14T00:00:00+00:00", "quality": "GOOD", "value": value}]}


class RefusalTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.backend, self.buffer = Backend(), Buffer(":memory:")
        self.addCleanup(self.buffer.connection.close)
        self.kept, self.removed = str(uuid4()), str(uuid4())
        for identity in (self.kept, self.removed):
            self.backend.documents[identity] = {"assignment_id": identity}
        self.supervisor = Supervisor(self.backend, self.buffer, {}, refresh_seconds=3600, jitter=lambda: 0)
        self.supervisor.running.update({self.kept: None, self.removed: None})

    async def asyncSetUp(self):
        # The stand-in serves raw documents; skip checksum validation for these probes only.
        async def configuration(assignment_id):
            self.backend._call(f"assignments/{assignment_id}/protocol-configuration/", version=2)
            return self.backend.documents[str(assignment_id)]

        self.backend.assignment_configuration = configuration

    async def test_mixed_batch_is_split_and_the_licensed_groups_are_delivered(self):
        self.buffer.add_groups([_group(self.kept, 1), _group(self.removed, 2)])
        self.buffer.add_groups([_group(self.kept, 3)])
        self.backend.refused.add(self.removed)
        self.assertEqual(await self.supervisor.send_pending(), 2)
        delivered = [group["assignment_id"] for batch in self.backend.batches for group in batch["groups"]]
        self.assertEqual(delivered, [self.kept, self.kept])
        stats = self.buffer.stats()
        self.assertEqual((stats["pending_batches"], stats["quarantined_batches"]), (0, 1))
        quarantined = json.loads(self.buffer.connection.execute("SELECT body FROM quarantine").fetchone()[0])
        self.assertEqual([g["assignment_id"] for g in quarantined["groups"]], [self.removed])
        self.assertEqual(self.supervisor.health[self.removed].state, "RETIRED")
        self.assertNotEqual(self.supervisor.sender["state"], "REFUSED")

    async def test_batch_of_only_the_removed_assignment_is_quarantined_when_another_is_served(self):
        self.buffer.add_groups([_group(self.removed, 2)])
        self.buffer.add_groups([_group(self.kept, 3)])
        self.backend.refused.add(self.removed)
        self.assertEqual(await self.supervisor.send_pending(), 1)
        self.assertEqual(self.buffer.stats()["quarantined_batches"], 1)

    async def test_refused_credential_still_stops_sending_and_keeps_every_batch(self):
        self.buffer.add_groups([_group(self.kept, 1), _group(self.removed, 2)])
        self.backend.credential_refused = True
        self.assertEqual(await self.supervisor.send_pending(), 0)
        self.assertEqual(self.supervisor.sender["state"], "REFUSED")
        stats = self.buffer.stats()
        self.assertEqual((stats["pending_batches"], stats["quarantined_batches"]), (1, 0))

    async def test_without_another_served_assignment_the_refusal_stays_fail_closed(self):
        self.supervisor.running.pop(self.kept)
        self.buffer.add_groups([_group(self.removed, 2)])
        self.backend.refused.add(self.removed)
        self.assertEqual(await self.supervisor.send_pending(), 0)
        self.assertEqual(self.supervisor.sender["state"], "REFUSED")
        self.assertEqual(self.buffer.stats()["pending_batches"], 1)

    def test_split_keeps_fifo_position_and_is_atomic(self):
        first = self.buffer.add_groups([_group(self.kept, 1), _group(self.removed, 2)])
        later = self.buffer.add_groups([_group(self.kept, 3)])
        batch_id, body = self.buffer.first()
        self.assertEqual(batch_id, first)
        replacement = self.buffer.split_refused(batch_id, body, [self.removed], 403, "test")
        self.assertEqual(self.buffer.first()[0], replacement)
        self.assertNotIn(later, {replacement})
        # A batch that is no longer pending is left alone.
        self.assertIsNone(self.buffer.split_refused(batch_id, body, [self.removed], 403, "test"))


if __name__ == "__main__":
    unittest.main()
