import asyncio
import struct
import unittest
from uuid import uuid4

from ums_edge.bacnet import BACnetIP, decode_read_property_ack, read_property_request


def ack(invoke_id, value_tag_and_data, object_id=b"\x00\x00\x00\x01"):
    apdu = bytes([0x30, invoke_id, 12]) + b"\x0c" + object_id + b"\x19\x55" + b"\x3e" + value_tag_and_data + b"\x3f"
    body = bytes([0x01, 0x00]) + apdu
    return struct.pack(">BBH", 0x81, 0x0A, 4 + len(body)) + body


class EncodingTest(unittest.TestCase):
    def test_read_property_frame(self):
        frame = read_property_request(7, 0, 1)
        # BVLC unicast, NPDU expecting reply, confirmed ReadProperty for analog-input 1 present-value.
        self.assertEqual(frame.hex(), "810a001101040005070c0c00000001195" + "5")

    def test_decodes_application_values(self):
        self.assertAlmostEqual(decode_read_property_ack(ack(7, b"\x44" + struct.pack(">f", 21.5)), 7), 21.5)
        self.assertEqual(decode_read_property_ack(ack(7, b"\x21\x2a"), 7), 42)
        self.assertEqual(decode_read_property_ack(ack(7, b"\x91\x01"), 7), 1)
        self.assertIs(decode_read_property_ack(ack(7, b"\x11"), 7), True)
        self.assertEqual(decode_read_property_ack(ack(7, b"\x31\xff"), 7), -1)

    def test_rejects_mismatched_and_error_responses(self):
        with self.assertRaises(ValueError):
            decode_read_property_ack(ack(8, b"\x21\x01"), 7)
        error = bytes([0x81, 0x0A, 0x00, 0x0B, 0x01, 0x00, 0x50, 0x07, 0x0C, 0x91, 0x02])
        with self.assertRaisesRegex(ValueError, "error"):
            decode_read_property_ack(error, 7)
        truncated = ack(7, b"\x44\x00\x00")
        with self.assertRaises(ValueError):
            decode_read_property_ack(truncated, 7)


class SimulatorTest(unittest.IsolatedAsyncioTestCase):
    async def start(self, reply):
        received = []
        loop = asyncio.get_running_loop()

        class Device(asyncio.DatagramProtocol):
            def connection_made(self, transport):
                self.transport = transport

            def datagram_received(self, data, address):
                received.append(data)
                response = reply(data)
                if response:
                    self.transport.sendto(response, address)

        transport, _ = await loop.create_datagram_endpoint(Device, local_addr=("127.0.0.1", 0))
        self.addCleanup(transport.close)
        return transport.get_extra_info("sockname")[1], received

    def config(self, port, **extra):
        return dict(protocol="BACNET_IP", read_only=True, host="127.0.0.1", port=port, timeout_seconds=1,
                    points=[dict(id=str(uuid4()), object_type="analog-input", instance=1)], **extra)

    async def test_reads_present_value_from_simulator(self):
        port, received = await self.start(lambda data: ack(data[8], b"\x44" + struct.pack(">f", 18.25)))
        result = await BACnetIP().read(self.config(port))
        self.assertAlmostEqual(result[0]["value"], 18.25)
        self.assertEqual(received[0][9], 12, "Only ReadProperty is sent.")

    async def test_silent_device_times_out(self):
        port, _ = await self.start(lambda data: None)
        with self.assertRaises(TimeoutError):
            await BACnetIP().read(self.config(port))

    async def test_write_or_unknown_objects_are_refused_before_sending(self):
        port, received = await self.start(lambda data: None)
        config = self.config(port)
        config["points"][0]["object_type"] = "device"
        with self.assertRaises(ValueError):
            await BACnetIP().read(config)
        config["read_only"] = False
        with self.assertRaises(ValueError):
            await BACnetIP().read(config)
        self.assertEqual(received, [])
