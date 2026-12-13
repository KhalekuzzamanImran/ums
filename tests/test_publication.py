"""Backend-published Modbus, SNMP and MQTT assignments (OpenAPI v1.24.0-rc.1 shape).

Documents follow the backend's protocol-configuration payload. The supervisor test runs the
real Client checksum logic and the real Modbus TCP adapter against a loopback simulator.
"""

import asyncio
import hashlib
import io
import json
import struct
import unittest
import urllib.error
from uuid import uuid4

from ums_edge.modbus import ModbusTCP
from ums_edge.publication import (
    Unsupported,
    decode_registers,
    normalize_trap,
    protocol_configuration,
)
from ums_edge.runtime import Buffer, Client
from ums_edge.snmp import ReceiverFeed, TrapReceiver
from ums_edge.supervisor import Supervisor


def _point(**fields):
    return {"id": str(uuid4()), "metric_id": 7, "measurement": str(uuid4()), "kind": "NUMERIC",
            "unit": "v", "scale": "0.1", "offset": "0"} | fields


def _modbus_document(port, *, points=None, unit_id=1, revision=1):
    document = {
        "version": 2, "revision": revision, "protocol": "MODBUS_TCP", "endpoint_id": str(uuid4()),
        "assignment_id": str(uuid4()), "device_location_id": None, "ownership": {},
        "commissioning_revision": 1, "commissioning_checksum": "0" * 64, "address": "127.0.0.1",
        "port": port, "options": {"unit_id": unit_id, "timeout_seconds": 2, "max_registers_per_request": 125},
        "collection": {"interval_seconds": 1, "timeout_seconds": 2, "retry_count": 0, "metric_ids": [7]},
        "credential_ref": None, "read_only": True,
        "points": points or [_point(function_code=4, address=20, register_count=1, data_type="UINT16",
                                    byte_order="BIG", word_order="BIG")],
    }
    canonical = json.dumps(document, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return document | {"checksum": hashlib.sha256(canonical.encode("ascii")).hexdigest()}


class DecodingTest(unittest.TestCase):
    def test_register_decoding_matches_the_backend_formats(self):
        self.assertEqual(decode_registers([0xFFFE], "INT16", "BIG", "BIG"), -2)
        self.assertEqual(decode_registers([0x0001, 0x0002], "UINT32", "BIG", "BIG"), 65538)
        self.assertEqual(decode_registers([0x0002, 0x0001], "UINT32", "BIG", "LITTLE"), 65538)
        high, low = struct.unpack(">HH", struct.pack(">f", 230.5))
        self.assertEqual(decode_registers([high, low], "FLOAT32", "BIG", "BIG"), 230.5)
        swapped = [int.from_bytes(struct.pack(">H", word)[::-1], "big") for word in (high, low)]
        self.assertEqual(decode_registers(swapped, "FLOAT32", "LITTLE", "BIG"), 230.5)


class TranslationTest(unittest.TestCase):
    def test_modbus_tcp_translation(self):
        configuration, interval, transform = protocol_configuration(_modbus_document(1502))
        self.assertEqual((configuration["host"], configuration["port"], configuration["unit"]), ("127.0.0.1", 1502, 1))
        self.assertEqual(configuration["points"][0] | {"id": None},
                         {"id": None, "function": 4, "address": 20, "count": 1})
        self.assertEqual(interval, 1)
        point = configuration["points"][0]["id"]
        self.assertEqual(transform([{"point_id": point, "value": 2300}])[0]["value"], 2300)

    def test_documents_the_collector_cannot_honor_are_refused(self):
        refusals = [
            _modbus_document(1502, unit_id=0),
            _modbus_document(1502, points=[_point(kind="STATE", function_code=3, address=1, register_count=1,
                                                  data_type="UINT16", byte_order="BIG", word_order="BIG")]),
            _modbus_document(1502, points=[_point(function_code=3, address=1, register_count=1,
                                                  data_type="FLOAT32", byte_order="BIG", word_order="BIG")]),
            _modbus_document(1502) | {"read_only": False},
            _modbus_document(1502) | {"protocol": "SNMP_TRAP"},
        ]
        mqtt = {"version": 2, "read_only": True, "protocol": "MQTT", "assignment_id": str(uuid4()),
                "address": "broker.test", "port": 8883, "credential_ref": str(uuid4()),
                "options": {"tls_enabled": False, "keepalive_seconds": 30, "clean_session": False},
                "points": [_point(topic_filter="meter/v", payload_type="JSON", value_path="voltage")]}
        snmp = {"version": 2, "read_only": True, "protocol": "SNMP", "address": "192.0.2.5", "port": 161,
                "credential_ref": str(uuid4()), "options": {"version": "3", "retries": 1},
                "collection": {"interval_seconds": 60, "timeout_seconds": 45},
                "points": [_point(oid="1.3.6.1.2.1.1.3.0")]}
        for document in [*refusals, mqtt, snmp]:
            with self.subTest(protocol=document["protocol"]), self.assertRaises(Unsupported):
                protocol_configuration(document)

    def test_snmp_and_mqtt_translation(self):
        snmp = {"version": 2, "read_only": True, "protocol": "SNMP", "address": "192.0.2.5", "port": 161,
                "credential_ref": "4d1c", "options": {"version": "3", "retries": 1},
                "collection": {"interval_seconds": 60, "timeout_seconds": 3},
                "points": [_point(oid="1.3.6.1.2.1.1.3.0")]}
        configuration, interval, _ = protocol_configuration(snmp)
        self.assertEqual((configuration["version"], configuration["credential_ref"], interval), ("v3", "4d1c", 60))
        mqtt = {"version": 2, "read_only": True, "protocol": "MQTT", "assignment_id": "a1",
                "address": "broker.test", "port": 8883, "credential_ref": "ref",
                "options": {"tls_enabled": True, "keepalive_seconds": 30, "clean_session": False,
                            "delivery": {"qos": 1, "allow_retained": False}},
                "points": [_point(topic_filter="meter/v", payload_type="JSON", value_path="$.voltage",
                                  timestamp_path="ts")]}
        configuration, interval, _ = protocol_configuration(mqtt)
        self.assertEqual((configuration["tls"], configuration["client_id"], configuration["retained"]),
                         (True, "ums-a1", "ignore"))
        self.assertEqual(configuration["points"][0]["field"], "voltage")


def _trap_document(*, address="127.0.0.1", notifications=None, revision=1):
    document = {
        "version": 2, "revision": revision, "protocol": "SNMP_TRAP", "endpoint_id": str(uuid4()),
        "assignment_id": str(uuid4()), "device_location_id": None, "ownership": {},
        "commissioning_revision": 1, "commissioning_checksum": "0" * 64, "address": address, "port": 162,
        "options": {"version": "3", "receiver": "edge_receiver", "notifications": notifications or [
            {"enterprise_oid": "1.3.6.1.4.1.20", "notification_oid": "1.3.6.1.4.1.20.1", "mappings": []}]},
        "collection": {}, "credential_ref": str(uuid4()), "read_only": True,
        "points": [_point(oid="1.3.6.1.4.1.20.4")],
    }
    canonical = json.dumps(document, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return document | {"checksum": hashlib.sha256(canonical.encode("ascii")).hexdigest()}


def _received(source="192.0.2.9:50162", notification="1.3.6.1.4.1.20.1", **extra):
    return {"received_at": "2026-12-13T00:00:00+00:00", "source": source, "security_model": 3,
            "security_name": "collector", "truncated": False, "bindings": [
                {"oid": "1.3.6.1.2.1.1.3.0", "value": "12345"},
                {"oid": "1.3.6.1.6.3.1.1.4.1.0", "value": notification},
                {"oid": "1.3.6.1.4.1.20.4", "value": "250"},
                {"oid": "1.3.6.1.4.1.20.5", "value": "door open"}]} | extra


class TrapTranslationTest(unittest.TestCase):
    def test_published_notifications_are_normalized_and_others_withheld(self):
        configuration, interval, transform = protocol_configuration(_trap_document(address="192.0.2.9"))
        self.assertTrue(configuration["events"])
        self.assertEqual((configuration["host"], interval), ("192.0.2.9", 5))
        event = normalize_trap(_received(), configuration)
        self.assertEqual((event["enterprise_oid"], event["notification_oid"], event["source_port"]),
                         ("1.3.6.1.4.1.20", "1.3.6.1.4.1.20.1", 50162))
        # Engineering values stay raw (the backend applies mapping scale); sysUpTime is dropped.
        self.assertEqual(event["varbinds"], {"1.3.6.1.4.1.20.4": 250, "1.3.6.1.4.1.20.5": "door open"})
        self.assertIsNone(normalize_trap(_received(source="192.0.2.10:162"), configuration))
        self.assertIsNone(normalize_trap(_received(notification="1.3.6.1.4.1.20.9"), configuration))
        self.assertIsNone(normalize_trap(_received(truncated=True), configuration))
        self.assertEqual(len(transform([_received(), _received(source="192.0.2.10:162")])), 1)
        # Distinct receptions get distinct identities; identity is fixed once spooled.
        self.assertNotEqual(normalize_trap(_received(), configuration)["event_id"], event["event_id"])

    def test_snmpv1_style_notifications_derive_the_enterprise(self):
        document = _trap_document(address="192.0.2.9", notifications=[
            {"enterprise_oid": "1.3.6.1.4.1.20", "notification_oid": "1.3.6.1.4.1.20.0.3", "mappings": []}])
        configuration = protocol_configuration(document)[0]
        self.assertEqual(normalize_trap(_received(notification="1.3.6.1.4.1.20.0.3"), configuration)
                         ["enterprise_oid"], "1.3.6.1.4.1.20")

    def test_refuses_incomplete_event_publications(self):
        for change in ({"options": {"version": "1", "receiver": "r", "notifications": []}},
                       {"credential_ref": None}, {"address": "not-an-address"},
                       {"options": {"version": "3", "receiver": "r", "notifications": []}}):
            with self.assertRaises(Unsupported):
                protocol_configuration(_trap_document() | change)

    def test_event_spool_keeps_identities_until_a_complete_receipt(self):
        buffer = Buffer(":memory:")
        self.addCleanup(buffer.connection.close)
        configuration = protocol_configuration(_trap_document(address="192.0.2.9"))[0]
        events = [normalize_trap(_received(), configuration)]
        with self.assertRaises(ValueError):
            buffer.add_events(uuid4(), 1, events + events)
        batch_id = buffer.add_events(uuid4(), 1, events)
        _, body = buffer.first()
        with self.assertRaises(ValueError):
            buffer.confirm(batch_id, body, {"accepted": 0, "events": []})
        self.assertEqual(json.loads(buffer.first()[1])["events"][0]["event_id"], events[0]["event_id"])
        buffer.confirm(batch_id, body, {"accepted": 1, "events": [str(uuid4())]})
        self.assertIsNone(buffer.first())


class StandIn(Client):
    """Real Client logic over an in-memory transport serving the backend's two routes."""

    def __init__(self):
        super().__init__("https://backend.test", uuid4(), lambda: "fixture-only", experimental_v2=True)
        self.documents, self.acknowledged, self.batches, self.routes = {}, [], [], []
        self.events, self.event_refusal = [], None

    def _call(self, route, body=None, *, version=1):
        self.routes.append(route)
        parts = route.strip("/").split("/")
        if parts[0] == "assignments":
            if parts[2] == "configuration":
                raise urllib.error.HTTPError("https://backend.test/", 409, "protocol route", {}, io.BytesIO())
            if parts[2] == "protocol-configuration":
                return self.documents[parts[1]]
            if parts[2] == "events":
                if self.event_refusal:
                    raise urllib.error.HTTPError("https://backend.test/", self.event_refusal, "refused", {},
                                                 io.BytesIO())
                events = json.loads(body)["events"]
                self.events.append((parts[1], json.loads(body)))
                return {"accepted": len(events), "events": [str(uuid4()) for _ in events]}
            self.acknowledged.append((parts[1], json.loads(body)["checksum"]))
            return None
        data = json.loads(body)
        self.batches.append(data)
        count = sum(len(group["observations"]) for group in data["groups"])
        return {"batch_id": data["batch_id"], "accepted": count, "rejected": 0, "inserted": count, "duplicates": 0}


class SupervisorProtocolTest(unittest.IsolatedAsyncioTestCase):
    async def test_published_modbus_assignment_is_acknowledged_collected_and_delivered(self):
        requests = []
        high, low = struct.unpack(">HH", struct.pack(">f", 230.5))

        async def simulator(reader, writer):
            try:
                while True:
                    request = struct.unpack(">HHHBBHH", await reader.readexactly(12))
                    requests.append(request)
                    transaction, _, _, unit, function, _, count = request
                    registers = [high, low][:count]
                    writer.write(struct.pack(f">HHHBBB{count}H", transaction, 0, 3 + 2 * count, unit, function,
                                             2 * count, *registers))
                    await writer.drain()
            except asyncio.IncompleteReadError:
                pass
            finally:
                writer.close()

        server = await asyncio.start_server(simulator, "127.0.0.1", 0)
        async with server:
            port = server.sockets[0].getsockname()[1]
            point = _point(function_code=3, address=100, register_count=2, data_type="FLOAT32",
                           byte_order="BIG", word_order="BIG")
            document = _modbus_document(port, points=[point])
            backend, buffer = StandIn(), Buffer(":memory:")
            self.addCleanup(buffer.connection.close)
            backend.documents[document["assignment_id"]] = document
            supervisor = Supervisor(backend, buffer, {"MODBUS_TCP": ModbusTCP()}, refresh_seconds=3600,
                                    jitter=lambda: 0)
            self.addAsyncCleanup(supervisor.shutdown)
            self.assertTrue(await supervisor.apply(document["assignment_id"]))
            self.assertEqual(backend.acknowledged, [(document["assignment_id"], document["checksum"])])
            self.assertIn(f"assignments/{document['assignment_id']}/protocol-configuration/", backend.routes)
            for _ in range(250):
                if buffer.first():
                    break
                await asyncio.sleep(0.02)
            self.assertEqual(await supervisor.send_pending(), 1)
            observation = backend.batches[0]["groups"][0]["observations"][0]
            # Decoded FLOAT32, unscaled: the backend applies the published scale once.
            self.assertEqual((observation["point_id"], observation["value"]), (point["id"], 230.5))
            self.assertEqual(requests[0][4:], (3, 100, 2))


class SupervisorEventTest(unittest.IsolatedAsyncioTestCase):
    async def test_authenticated_inform_is_spooled_and_delivered_to_the_event_route(self):
        from pysnmp.hlapi.v3arch.asyncio import (
            ContextData,
            NotificationType,
            ObjectIdentity,
            ObjectType,
            SnmpEngine,
            UdpTransportTarget,
            UsmUserData,
            send_notification,
            usmAesCfb128Protocol,
            usmHMAC192SHA256AuthProtocol,
        )
        from pysnmp.proto.rfc1902 import Integer32

        from tests.test_snmp import USER

        receiver = TrapReceiver(v3_users=[(USER, None)])
        host, port = await receiver.start()
        self.addCleanup(receiver.close)
        document = _trap_document(address=host)
        backend, buffer = StandIn(), Buffer(":memory:")
        self.addCleanup(buffer.connection.close)
        backend.documents[document["assignment_id"]] = document
        supervisor = Supervisor(backend, buffer, {"SNMP_TRAP": ReceiverFeed(receiver)}, refresh_seconds=3600,
                                jitter=lambda: 0)
        self.addAsyncCleanup(supervisor.shutdown)
        self.assertTrue(await supervisor.apply(document["assignment_id"]))

        sender = SnmpEngine()
        self.addCleanup(sender.close_dispatcher)
        target = await UdpTransportTarget.create((host, port), timeout=1, retries=0)
        notification = NotificationType(ObjectIdentity("1.3.6.1.4.1.20.1")).add_varbinds(
            ObjectType(ObjectIdentity("1.3.6.1.4.1.20.4"), Integer32(250)))
        error, *_ = await send_notification(
            sender, UsmUserData(USER.user, USER.auth_key, USER.priv_key,
                                authProtocol=usmHMAC192SHA256AuthProtocol, privProtocol=usmAesCfb128Protocol),
            target, ContextData(), "inform", notification)
        self.assertIsNone(error)
        for _ in range(400):
            if buffer.first():
                break
            await asyncio.sleep(0.02)
        spooled = json.loads(buffer.first()[1])["events"][0]

        # A refused credential or entitlement (403) keeps the events pending, never deleted.
        backend.event_refusal = 403
        self.assertEqual(await supervisor.send_pending(), 0)
        self.assertEqual(buffer.stats()["pending_batches"], 1)
        backend.event_refusal = None
        self.assertEqual(await supervisor.send_pending(), 1)
        assignment, request = backend.events[0]
        self.assertEqual((assignment, request["revision"]), (document["assignment_id"], 1))
        self.assertEqual(request["events"][0]["event_id"], spooled["event_id"])
        self.assertEqual(request["events"][0]["varbinds"]["1.3.6.1.4.1.20.4"], 250)
        self.assertEqual(request["events"][0]["notification_oid"], "1.3.6.1.4.1.20.1")
        self.assertIsNone(buffer.first())
        self.assertEqual(supervisor.health[document["assignment_id"]].observations, 1)
