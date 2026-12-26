"""SNMP polling and notification receipt against an isolated loopback agent simulator.

The simulator is a pysnmp command responder bound to 127.0.0.1 on an ephemeral port,
serving the standard SNMPv2-MIB system group. No external device is contacted.
"""

import asyncio
import socket
import unittest
from uuid import uuid4

from pysnmp.carrier.asyncio.dgram import udp
from pysnmp.entity import config, engine
from pysnmp.entity.rfc3413 import cmdrsp, context
from pysnmp.hlapi.v3arch.asyncio import (
    CommunityData,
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

from ums_edge.snmp import (
    Community,
    SnmpAuthenticationError,
    SnmpConfigurationError,
    SnmpPoller,
    SnmpTimeout,
    TrapReceiver,
    V3Credential,
)

USER = V3Credential("collector", "SHA256", "synthetic-auth-1", "AES128", "synthetic-priv-1")
SYS_UPTIME, SYS_SERVICES, SYS_DESCR = "1.3.6.1.2.1.1.3.0", "1.3.6.1.2.1.1.7.0", "1.3.6.1.2.1.1.1.0"
MISSING = "1.3.6.1.2.1.1.99.0"


def _bound_socket():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.setblocking(False)
    return sock


class Agent:
    """Loopback SNMP agent with one SNMPv3 user and an optional v2c community."""

    async def start(self, community=None):
        self.engine = engine.SnmpEngine()
        sock = _bound_socket()
        self.port = sock.getsockname()[1]
        transport = udp.UdpAsyncioTransport().open_server_mode(sock=sock)
        config.add_transport(self.engine, udp.DOMAIN_NAME, transport)
        config.add_v3_user(
            self.engine, USER.user, config.USM_AUTH_HMAC192_SHA256, USER.auth_key,
            config.USM_PRIV_CFB128_AES, USER.priv_key,
        )
        config.add_vacm_user(self.engine, 3, USER.user, "authPriv", (1, 3, 6, 1, 2, 1, 1))
        if community:
            config.add_v1_system(self.engine, "simulator-area", community)
            config.add_vacm_user(self.engine, 2, "simulator-area", "noAuthNoPriv", (1, 3, 6, 1, 2, 1, 1))
        snmp_context = context.SnmpContext(self.engine)
        cmdrsp.GetCommandResponder(self.engine, snmp_context)
        cmdrsp.SetCommandResponder(self.engine, snmp_context)
        self.requests = []
        self.engine.observer.register_observer(
            lambda eng, point, variables, ctx: self.requests.append(variables.get("pdu").__class__.__name__),
            "rfc3412.receiveMessage:request",
        )
        await transport._lport

    def close(self):
        self.engine.close_dispatcher()


def configuration(agent_port, points, /, **overrides):
    return {
        "protocol": "SNMP", "read_only": True, "host": "127.0.0.1", "port": agent_port, "version": "v3",
        "timeout_seconds": 0.5, "retries": 0, "credential_ref": "plant-agent",
        "points": [{"id": str(point_id), "oid": oid} for point_id, oid in points],
    } | overrides


class SnmpPollingTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.agent = Agent()
        await self.agent.start(community="synthetic-community")
        self.addCleanup(self.agent.close)

    def poller(self, credential=USER, **options):
        poller = SnmpPoller(lambda reference: credential, **options)
        self.addCleanup(poller.close)
        return poller

    async def test_v3_authpriv_get_returns_numeric_points_and_classifies_the_rest(self):
        points = {name: uuid4() for name in ("uptime", "services", "descr", "missing")}
        oids = {"uptime": SYS_UPTIME, "services": SYS_SERVICES, "descr": SYS_DESCR, "missing": MISSING}
        poller = self.poller()
        observations = await poller.read(configuration(self.agent.port, [(points[n], oids[n]) for n in points]))
        by_point = {row["point_id"]: row for row in observations}
        self.assertEqual(set(by_point), {str(points["uptime"]), str(points["services"])})
        self.assertIsInstance(by_point[str(points["uptime"])]["value"], int)
        self.assertIsInstance(by_point[str(points["services"])]["value"], int)
        self.assertTrue(all(row["quality"] == "GOOD" and row["observed_at"].endswith("+00:00") for row in observations))
        self.assertEqual(
            {(d["point_id"], d["kind"]) for d in poller.diagnostics},
            {(str(points["descr"]), "UNSUPPORTED_TYPE"), (str(points["missing"]), "NOT_AVAILABLE")},
        )
        # The adapter only ever issued GET requests.
        self.assertEqual(set(self.agent.requests), {"GetRequestPDU"})

    async def test_many_points_are_split_into_bounded_requests(self):
        points = [(uuid4(), SYS_SERVICES if index % 2 else SYS_UPTIME) for index in range(2)]
        # Distinct OIDs are required; use the two supported scalars plus padding of missing instances.
        points += [(uuid4(), f"1.3.6.1.2.1.1.9.1.2.{index}") for index in range(1, 70)]
        poller = self.poller()
        observations = await poller.read(configuration(self.agent.port, points))
        self.assertEqual(len(observations), 2)
        self.assertEqual(len(poller.diagnostics), 69)
        self.assertGreaterEqual(len(self.agent.requests), 3)

    async def test_wrong_keys_unknown_users_and_silence_are_classified(self):
        wrong = V3Credential("collector", "SHA256", "not-the-auth-key", "AES128", "synthetic-priv-1")
        with self.assertRaises((SnmpAuthenticationError, SnmpTimeout)) as raised:
            await self.poller(wrong).read(configuration(self.agent.port, [(uuid4(), SYS_UPTIME)]))
        self.assertIn(raised.exception.kind, {"AUTHENTICATION", "TIMEOUT"})
        unknown = V3Credential("intruder", "SHA256", "synthetic-auth-1", "AES128", "synthetic-priv-1")
        with self.assertRaises(SnmpAuthenticationError):
            await self.poller(unknown).read(configuration(self.agent.port, [(uuid4(), SYS_UPTIME)]))
        silent = _bound_socket()  # bound but never answers
        self.addCleanup(silent.close)
        with self.assertRaises(SnmpTimeout):
            await self.poller().read(configuration(silent.getsockname()[1], [(uuid4(), SYS_UPTIME)]))

    async def test_configuration_is_validated_and_v2c_requires_opt_in(self):
        point = [(uuid4(), SYS_SERVICES)]
        for bad in (
            {"read_only": False}, {"version": "v1"}, {"version": "v2c"}, {"port": 0}, {"retries": 9},
            {"timeout_seconds": 0}, {"credential_ref": ""}, {"host": "bad host"},
            {"points": [{"id": str(uuid4()), "oid": "1.3.6.1.x"}]},
            {"points": [{"id": str(uuid4()), "oid": SYS_UPTIME}, {"id": str(uuid4()), "oid": SYS_UPTIME}]},
        ):
            with self.assertRaises(SnmpConfigurationError, msg=bad):
                await self.poller().read(configuration(self.agent.port, point, **bad))
        with self.assertRaises(SnmpConfigurationError):
            V3Credential("collector", "MD5", "synthetic-auth-1")
        with self.assertRaises(SnmpConfigurationError):
            V3Credential("collector", "SHA", "synthetic-auth-1", "DES", "synthetic-priv-1")
        self.assertNotIn("synthetic-auth-1", repr(USER))
        v2c = self.poller(Community("synthetic-community"), allow_v2c=True)
        rows = await v2c.read(configuration(self.agent.port, point, version="v2c"))
        self.assertIsInstance(rows[0]["value"], int)
        with self.assertRaises(SnmpConfigurationError):  # a v3 endpoint never falls back to a community
            await v2c.read(configuration(self.agent.port, point))


class TrapReceiverTest(unittest.IsolatedAsyncioTestCase):
    async def test_receives_authenticated_informs_and_v2c_traps_and_bounds_the_queue(self):
        receiver = TrapReceiver(v3_users=[(USER, None)], communities=[Community("trap-community")], max_queue=2)
        host, port = await receiver.start()
        self.addCleanup(receiver.close)
        sender = SnmpEngine()
        self.addCleanup(sender.close_dispatcher)
        target = await UdpTransportTarget.create((host, port), timeout=1, retries=0)
        notification = NotificationType(ObjectIdentity("1.3.6.1.6.3.1.1.5.3")).add_varbinds(
            ObjectType(ObjectIdentity("1.3.6.1.2.1.2.2.1.1.7"), Integer32(7))
        )
        error, *_ = await send_notification(
            sender, UsmUserData(USER.user, USER.auth_key, USER.priv_key,
                                authProtocol=usmHMAC192SHA256AuthProtocol, privProtocol=usmAesCfb128Protocol),
            target, ContextData(), "inform", notification,
        )
        self.assertIsNone(error)
        event = await asyncio.wait_for(receiver.queue.get(), 2)
        self.assertEqual((event["security_model"], event["security_name"]), (3, "collector"))
        self.assertIn({"oid": "1.3.6.1.2.1.2.2.1.1.7", "value": "7"}, event["bindings"])
        # An inform with the wrong key is refused and never queued.
        bad = await send_notification(
            sender, UsmUserData(USER.user, "not-the-auth-key", USER.priv_key,
                                authProtocol=usmHMAC192SHA256AuthProtocol, privProtocol=usmAesCfb128Protocol),
            target, ContextData(), "inform", notification,
        )
        self.assertIsNotNone(bad[0])
        await send_notification(sender, CommunityData("wrong-community"), target, ContextData(), "trap", notification)
        for _ in range(3):
            await send_notification(sender, CommunityData("trap-community"), target, ContextData(), "trap", notification)
        for _ in range(20):
            if receiver.queue.full() and receiver.dropped:
                break
            await asyncio.sleep(0.05)
        self.assertEqual((receiver.queue.qsize(), receiver.dropped), (2, 1))
        self.assertEqual(receiver.queue.get_nowait()["security_model"], 2)


if __name__ == "__main__":
    unittest.main()
