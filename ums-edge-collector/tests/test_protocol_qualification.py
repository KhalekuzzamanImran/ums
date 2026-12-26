"""The protocol qualification stand-ins answer the real adapters, and nothing else."""

import asyncio
import struct
import unittest
from uuid import uuid4

from ums_edge import protocol_qualification as qualification
from ums_edge.modbus import ModbusTCP
from ums_edge.modbus_rtu import ModbusRTUOverTCP
from ums_edge.publication import protocol_configuration
from ums_edge.snmp import ReceiverFeed, SnmpPoller, TrapReceiver

from tests.test_publication import _modbus_document, _point
from tests.test_snmp import USER


async def _read(adapter, protocol, port, point):
    """Translate a backend-shaped document exactly as the collector does, then read once."""
    document = _modbus_document(port, points=[point]) | {"protocol": protocol}
    configuration, _, transform = protocol_configuration(document)
    return transform(await adapter.read(configuration))


class StandInTest(unittest.IsolatedAsyncioTestCase):
    async def test_modbus_tcp_and_rtu_gateway_serve_function_3_only(self):
        tcp_counter, rtu_counter = qualification.Counter(), qualification.Counter()
        tcp = await qualification._modbus_tcp(tcp_counter)
        rtu = await qualification._modbus_rtu_gateway(rtu_counter)
        self.addCleanup(tcp.close)
        self.addCleanup(rtu.close)
        point = _point(function_code=3, address=20, register_count=1, data_type="UINT16",
                       byte_order="BIG", word_order="BIG")
        rows = await _read(ModbusTCP(), "MODBUS_TCP", tcp.sockets[0].getsockname()[1], point)
        self.assertEqual([(row["point_id"], row["value"]) for row in rows],
                         [(point["id"], qualification.MODBUS_TCP_VALUE)])
        rows = await _read(ModbusRTUOverTCP(), "MODBUS_RTU_TCP", rtu.sockets[0].getsockname()[1], point)
        self.assertEqual([(row["point_id"], row["value"]) for row in rows],
                         [(point["id"], qualification.MODBUS_RTU_VALUE)])
        # A write (function 6) is refused by the stand-in, never applied.
        reader, writer = await asyncio.open_connection("127.0.0.1", tcp.sockets[0].getsockname()[1])
        writer.write(struct.pack(">HHHBBHH", 9, 0, 6, 1, 6, 20, 1))
        await writer.drain()
        reply = await reader.readexactly(9)
        writer.close()
        self.assertEqual(reply[7], 0x86)
        self.assertEqual((tcp_counter.served, tcp_counter.refused, rtu_counter.served), (1, 1, 1))

    async def test_snmp_agent_serves_the_synthetic_scalar_to_the_v3_poller(self):
        agent = qualification._Agent()
        port = await agent.start(USER)
        self.addCleanup(agent.close)
        poller = SnmpPoller(lambda reference: USER)
        self.addCleanup(poller.close)
        point = str(uuid4())
        rows = await poller.read({
            "protocol": "SNMP", "read_only": True, "host": "127.0.0.1", "port": port, "version": "v3",
            "timeout_seconds": 1.0, "retries": 0, "credential_ref": "agent",
            "points": [{"id": point, "oid": ".".join(map(str, qualification.SNMP_OID)) + ".0"}],
        })
        self.assertEqual([(row["point_id"], row["value"]) for row in rows], [(point, qualification.SNMP_VALUE)])
        self.assertEqual(set(agent.requests), {"GetRequestPDU"})

    async def test_inform_reaches_the_receiver_feed(self):
        receiver = TrapReceiver(v3_users=[(USER, None)])
        host, port = await receiver.start()
        self.addCleanup(receiver.close)
        self.assertTrue(await qualification._inform((host, port), USER, "1.3.6.1.4.1.20.1", "1.3.6.1.4.1.20.4", 250))
        feed = ReceiverFeed(receiver)
        for _ in range(100):
            events = await feed.read({"host": host})
            if events:
                break
            await asyncio.sleep(0.02)
        self.assertEqual(len(events), 1)


if __name__ == "__main__":
    unittest.main()
