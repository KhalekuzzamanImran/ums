import hashlib
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from ums_edge.runtime import Buffer, Client


class AssignmentTest(unittest.IsolatedAsyncioTestCase):
    async def test_checksum_acknowledgment_and_grouped_receipt(self):
        assignment = str(uuid4())
        config = {"version": 2, "assignment_id": assignment, "revision": 4, "read_only": True}
        canonical = json.dumps(config, sort_keys=True, separators=(",", ":")).encode("ascii")
        config["checksum"] = hashlib.sha256(canonical).hexdigest()
        client = Client("https://localhost", uuid4(), lambda: "fixture-only", experimental_v2=True)
        with patch.object(client, "_call", return_value=config) as transport:
            self.assertEqual(await client.assignment_configuration(assignment), config)
            transport.assert_called_once_with(f"assignments/{assignment}/configuration/", version=2)
            transport.reset_mock()
            await client.acknowledge_assignment(config)
            route, raw = transport.call_args.args
            self.assertEqual(route, f"assignments/{assignment}/acknowledgment/")
            self.assertEqual(json.loads(raw), {"revision": 4, "checksum": config["checksum"]})
            with self.assertRaises(ValueError):
                await client.acknowledge_assignment({**config, "revision": 5})

        buffer = Buffer(":memory:")
        try:
            identity = buffer.add_groups([{"assignment_id": assignment, "revision": 4, "observations": [{"value": 2}]}])
            receipt = dict(batch_id=identity, accepted=1, rejected=0, duplicates=0, inserted=1)
            with patch.object(client, "_call", return_value=receipt) as transport:
                self.assertTrue(await client.flush_one(buffer))
                self.assertEqual(transport.call_args.kwargs["version"], 2)
            self.assertIsNone(buffer.first())
        finally:
            buffer.connection.close()

    async def test_v2_transport_is_disabled_by_default(self):
        client = Client("https://localhost", uuid4(), lambda: "fixture-only")
        with self.assertRaisesRegex(ValueError, "disabled"):
            await client.assignment_configuration(uuid4())
