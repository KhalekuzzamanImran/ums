"""The Track E runner's synthetic device answers only present-value reads, through the real adapter."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from ums_edge.bacnet import BACnetIP, read_property_request
from ums_edge.qualification import SyntheticDevice, main, synthetic_value
from ums_edge.runtime import collector_credential_file


class SyntheticDeviceTest(unittest.IsolatedAsyncioTestCase):
    async def test_real_adapter_reads_fixed_synthetic_values(self):
        loop = asyncio.get_running_loop()
        device = SyntheticDevice()
        transport, _ = await loop.create_datagram_endpoint(lambda: device, local_addr=("127.0.0.1", 0))
        self.addCleanup(transport.close)
        port = transport.get_extra_info("sockname")[1]
        points = [dict(id=str(uuid4()), object_type="analog-input", instance=index) for index in (0, 3)]
        rows = await BACnetIP().read(dict(protocol="BACNET_IP", read_only=True, host="127.0.0.1", port=port,
                                          timeout_seconds=1, points=points))
        self.assertEqual([row["value"] for row in rows], [synthetic_value(0), synthetic_value(3)])
        self.assertEqual(device.requests, 2)
        # Anything other than a confirmed present-value ReadProperty of an analog object is ignored.
        device.datagram_received(read_property_request(1, 3, 1), ("127.0.0.1", 9))
        device.datagram_received(b"\x81\x0a\x00\x04", ("127.0.0.1", 9))
        self.assertEqual((device.requests, device.ignored), (2, 2))


class RunnerArgumentsTest(unittest.TestCase):
    def test_mount_can_rotate_token_without_changing_collector_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            credential = Path(directory) / "collector.json"
            replacement = credential.with_suffix(".next")
            identity = uuid4()
            first, next_token = uuid4().hex, uuid4().hex
            credential.write_text(json.dumps({"collector": str(identity), "token": first}))
            parsed, current = collector_credential_file(credential)
            self.assertEqual(parsed, identity)
            self.assertEqual(current(), first)
            replacement.write_text(json.dumps({"collector": str(identity), "token": next_token}))
            replacement.replace(credential)
            self.assertEqual(current(), next_token)
            replacement.write_text(json.dumps({"collector": str(uuid4()), "token": next_token}))
            replacement.replace(credential)
            with self.assertRaisesRegex(ValueError, "different collector"):
                current()

    def test_collection_requires_an_assignment_and_device_port(self):
        with tempfile.TemporaryDirectory() as directory:
            credential = Path(directory) / "collector.json"
            credential.write_text(json.dumps({"collector": str(uuid4()), "token": "x" * 40}))
            with self.assertRaises(SystemExit):
                main(["--base-url", "https://127.0.0.1:1", "--credential-file", str(credential),
                      "--ca-file", "ca.pem", "--buffer", ":memory:"])

    def test_plain_http_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            credential = Path(directory) / "collector.json"
            credential.write_text(json.dumps({"collector": str(uuid4()), "token": "x" * 40}))
            with self.assertRaisesRegex(ValueError, "HTTPS"):
                main(["--mode", "send-only", "--base-url", "http://127.0.0.1:1", "--credential-file",
                      str(credential), "--ca-file", "", "--buffer", ":memory:"])


if __name__ == "__main__":
    unittest.main()
