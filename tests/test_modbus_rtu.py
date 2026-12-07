import asyncio
import struct
import unittest
from uuid import uuid4

from ums_edge.modbus_rtu import ModbusRTU, ModbusRTUOverTCP, crc16, read_request


def frame(body):
    return body + struct.pack("<H", crc16(body))


class FramingTest(unittest.TestCase):
    def test_reference_crc_vector(self):
        # Standard example: read 10 holding registers from unit 1 at address 0.
        self.assertEqual(read_request(1, 3, 0, 10), bytes.fromhex("01030000000AC5CD"))

    def test_only_register_reads_can_be_encoded(self):
        for function in (5, 6, 15, 16):
            with self.assertRaises(ValueError):
                read_request(1, function, 0, 1)
        with self.assertRaises(ValueError):
            read_request(0, 3, 0, 1)


class RTUOverTCPSimulatorTest(unittest.IsolatedAsyncioTestCase):
    async def serve(self, respond):
        requests = []

        async def handler(reader, writer):
            try:
                while True:
                    request = await reader.readexactly(8)
                    requests.append(request)
                    writer.write(respond(request))
                    await writer.drain()
            except asyncio.IncompleteReadError:
                pass
            finally:
                writer.close()

        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        self.addAsyncCleanup(server.wait_closed)
        self.addCleanup(server.close)
        return server.sockets[0].getsockname()[1], requests

    def config(self, port, **point):
        return dict(protocol="MODBUS_RTU_TCP", read_only=True, host="127.0.0.1", port=port, unit=7,
                    timeout_seconds=2,
                    points=[dict(id=str(uuid4()), function=3, address=100, **point)])

    async def test_reads_registers_and_validates_crc(self):
        def respond(request):
            unit, function, _, count = struct.unpack(">BBHH", request[:6])
            values = [1000 + index for index in range(count)]
            return frame(struct.pack(f">BBB{count}H", unit, function, 2 * count, *values))

        port, requests = await self.serve(respond)
        single = await ModbusRTUOverTCP().read(self.config(port))
        self.assertEqual(single[0]["value"], 1000)
        pair = await ModbusRTUOverTCP().read(self.config(port, count=2))
        self.assertEqual(pair[0]["value"], [1000, 1001])
        self.assertEqual(requests[0], read_request(7, 3, 100, 1))

    async def test_corrupt_crc_and_exception_frames_are_rejected(self):
        def corrupt(request):
            body = struct.pack(">BBBH", 7, 3, 2, 42)
            return body + b"\x00\x00"

        port, _ = await self.serve(corrupt)
        with self.assertRaisesRegex(ValueError, "CRC"):
            await ModbusRTUOverTCP().read(self.config(port))

        port, _ = await self.serve(lambda request: frame(bytes((7, 0x83, 2))))
        with self.assertRaisesRegex(ValueError, "illegal data address"):
            await ModbusRTUOverTCP().read(self.config(port))

    async def test_write_configuration_never_reaches_the_device(self):
        port, requests = await self.serve(lambda request: b"")
        config = self.config(port)
        config["points"][0]["function"] = 6
        with self.assertRaises(ValueError):
            await ModbusRTUOverTCP().read(config)
        config["read_only"] = False
        with self.assertRaises(ValueError):
            await ModbusRTUOverTCP().read(config)
        self.assertEqual(requests, [])


class SerialRTUTest(unittest.IsolatedAsyncioTestCase):
    async def test_serial_transport_must_be_supplied(self):
        config = dict(protocol="MODBUS_RTU", read_only=True, unit=1, timeout_seconds=1,
                      points=[dict(id=str(uuid4()), function=4, address=0)])
        with self.assertRaises(RuntimeError):
            await ModbusRTU().read(config)

    async def test_injected_serial_stream(self):
        reader = asyncio.StreamReader()
        reader.feed_data(frame(struct.pack(">BBBH", 1, 4, 2, 77)))
        written = []

        class Writer:
            def write(self, data):
                written.append(data)

            async def drain(self):
                pass

            def close(self):
                pass

        async def open_serial(configuration):
            return reader, Writer()

        config = dict(protocol="MODBUS_RTU", read_only=True, unit=1, timeout_seconds=1,
                      points=[dict(id=str(uuid4()), function=4, address=0)])
        result = await ModbusRTU(open_serial).read(config)
        self.assertEqual(result[0]["value"], 77)
        self.assertEqual(written, [read_request(1, 4, 0, 1)])
