import asyncio
import struct
import unittest
from uuid import uuid4

from ums_edge.modbus import ModbusTCP


class ModbusSimulatorTest(unittest.IsolatedAsyncioTestCase):
    async def test_read_only_tcp_loopback_simulator(self):
        recorded = []

        async def simulator(reader, writer):
            try:
                request = struct.unpack(">HHHBBHH", await reader.readexactly(12))
                recorded.append(request)
                transaction, _, _, unit, function, _, _ = request
                writer.write(struct.pack(">HHHBBBH", transaction, 0, 5, unit, function, 2, 1234))
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        server = await asyncio.start_server(simulator, "127.0.0.1", 0)
        async with server:
            config = dict(protocol="MODBUS_TCP", read_only=True, host="127.0.0.1",
                          port=server.sockets[0].getsockname()[1], unit=1, timeout_seconds=2,
                          points=[dict(id=str(uuid4()), function=4, address=32)])
            result = await ModbusTCP().read(config)
            self.assertEqual(recorded, [(1, 0, 6, 1, 4, 32, 1)])
            self.assertEqual(result[0]["value"], 1234)
            config["points"][0]["function"] = 6
            with self.assertRaises(ValueError):
                await ModbusTCP().read(config)
            self.assertEqual(len(recorded), 1)
