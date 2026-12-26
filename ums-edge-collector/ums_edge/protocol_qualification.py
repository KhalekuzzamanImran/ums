"""Cross-process protocol qualification runner (Track E, per protocol).

Runs the production collector code (``Client`` with verified TLS, ``Supervisor``, the
durable ``Buffer`` and the real ``ModbusTCP``, ``ModbusRTUOverTCP``, ``SnmpPoller``,
``ReceiverFeed``/``TrapReceiver`` and ``MqttSubscriber`` adapters) against a real backend
URL, for backend-published assignments. The only stand-ins are field devices, all on
loopback in this process:

- a Modbus TCP server and a Modbus RTU-over-TCP gateway that answer function 3 (read
  holding registers) with fixed values and refuse everything else;
- an SNMPv3 (authPriv) agent that serves one synthetic read-only scalar;
- an SNMPv3 sender that sends authenticated informs to the collector's receiver;
- an MQTT device that publishes JSON readings to a disposable TLS broker the caller runs.

Secrets for ``credential_ref`` values come from ``--secrets``, a JSON file the caller
writes for this run only. It never contacts real equipment.

Modes: ``full`` collects and delivers until ``--until-sent`` receipts and every assignment
has observations (or ``--seconds`` passes); ``collect-only`` applies and collects without
delivery, so batches stay pending; ``send-only`` drains the buffer once.

Handshake: the simulators bind ephemeral loopback ports, written to ``--ports-out``; the
caller commissions endpoints at those ports, publishes them, and writes
``{"assignments": [...]}`` to ``--wait-for``.

The run's health report is printed as one JSON document on stdout.
"""

import argparse
import asyncio
import json
import os
import socket
import ssl
import struct
import sys
import time
from uuid import uuid4

from .modbus import ModbusTCP
from .modbus_rtu import ModbusRTUOverTCP, crc16
from .mqtt import MqttSubscriber
from .runtime import Buffer, Client, collector_credential_file
from .snmp import ReceiverFeed, SnmpPoller, TrapReceiver, V3Credential
from .supervisor import Supervisor

MODBUS_TCP_VALUE = 2305  # 230.5 after the published 0.1 scale
MODBUS_RTU_VALUE = 2290  # 229.0
SNMP_VALUE = 2295  # 229.5
SNMP_OID = (1, 3, 6, 1, 4, 1, 20, 7)
TRAP_VALUE = 250  # 25.0
MQTT_VALUE = 231.5


class Counter:
    def __init__(self):
        self.served = 0
        self.refused = 0


async def _modbus_tcp(counter):
    async def serve(reader, writer):
        try:
            while True:
                transaction, protocol, _, unit, function, _, count = struct.unpack(
                    ">HHHBBHH", await reader.readexactly(12))
                if protocol != 0 or function != 3 or not 1 <= count <= 125:
                    counter.refused += 1
                    writer.write(struct.pack(">HHHBBB", transaction, 0, 3, unit, function | 0x80, 1))
                else:
                    counter.served += 1
                    writer.write(struct.pack(f">HHHBBB{count}H", transaction, 0, 3 + 2 * count, unit, function,
                                             2 * count, *([MODBUS_TCP_VALUE] * count)))
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    return await asyncio.start_server(serve, "127.0.0.1", 0)


async def _modbus_rtu_gateway(counter):
    async def serve(reader, writer):
        try:
            while True:
                frame = await reader.readexactly(8)
                unit, function, _, count = struct.unpack(">BBHH", frame[:6])
                if struct.unpack("<H", frame[6:])[0] != crc16(frame[:6]) or function != 3 or not 1 <= count <= 125:
                    counter.refused += 1
                    body = bytes([unit, function | 0x80, 1])
                else:
                    counter.served += 1
                    body = struct.pack(f">BBB{count}H", unit, function, 2 * count, *([MODBUS_RTU_VALUE] * count))
                writer.write(body + struct.pack("<H", crc16(body)))
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    return await asyncio.start_server(serve, "127.0.0.1", 0)


class _Agent:
    """Loopback SNMPv3 authPriv agent serving one synthetic read-only scalar."""

    async def start(self, user):
        from pysnmp.carrier.asyncio.dgram import udp
        from pysnmp.entity import config, engine
        from pysnmp.entity.rfc3413 import cmdrsp, context
        from pysnmp.proto.rfc1902 import Integer32

        self.engine = engine.SnmpEngine()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))
        sock.setblocking(False)
        self.port = sock.getsockname()[1]
        transport = udp.UdpAsyncioTransport().open_server_mode(sock=sock)
        config.add_transport(self.engine, udp.DOMAIN_NAME, transport)
        config.add_v3_user(self.engine, user.user, config.USM_AUTH_HMAC192_SHA256, user.auth_key,
                           config.USM_PRIV_CFB128_AES, user.priv_key)
        config.add_vacm_user(self.engine, 3, user.user, "authPriv", SNMP_OID)
        builder = self.engine.get_mib_builder()
        scalar, instance = builder.import_symbols("SNMPv2-SMI", "MibScalar", "MibScalarInstance")
        builder.export_symbols(
            "__UMS-QUALIFICATION-MIB",
            scalar(SNMP_OID, Integer32()).setMaxAccess("read-only"),
            instance(SNMP_OID, (0,), Integer32(SNMP_VALUE)),
        )
        snmp_context = context.SnmpContext(self.engine)
        cmdrsp.GetCommandResponder(self.engine, snmp_context)
        self.requests = []
        self.engine.observer.register_observer(
            lambda eng, point, variables, ctx: self.requests.append(variables.get("pdu").__class__.__name__),
            "rfc3412.receiveMessage:request",
        )
        await transport._lport
        return self.port

    def close(self):
        self.engine.close_dispatcher()


async def _inform(receiver_address, user, notification, oid, value):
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

    sender = SnmpEngine()
    try:
        target = await UdpTransportTarget.create(receiver_address, timeout=2, retries=2)
        message = NotificationType(ObjectIdentity(notification)).add_varbinds(
            ObjectType(ObjectIdentity(oid), Integer32(value)))
        error, *_ = await send_notification(
            sender, UsmUserData(user.user, user.auth_key, user.priv_key,
                                authProtocol=usmHMAC192SHA256AuthProtocol, privProtocol=usmAesCfb128Protocol),
            target, ContextData(), "inform", message)
        return error is None
    finally:
        sender.close_dispatcher()


def _publisher(secrets, ca_file, host, port):
    import paho.mqtt.client as mqtt

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"qual-device-{uuid4().hex[:6]}")
    client.tls_set_context(ssl.create_default_context(cafile=ca_file))
    client.username_pw_set(secrets["username"], secrets["password"])
    client.connect(host, port)
    client.loop_start()
    return client


def _read_json(path):
    with open(path, encoding="utf-8") as stream:
        return json.load(stream)


def _write_json(path, data):
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(data, stream)


def _credentials(path, kind):
    """Resolve a ``credential_ref`` from the secrets file when the adapter first needs it.

    The caller adds the references after commissioning, which follows the port handshake.
    """

    def resolve(reference):
        entry = _read_json(path)["references"].get(reference)
        if entry is None or entry["type"] != kind:
            raise KeyError("Unknown credential reference.")
        if kind == "snmp_v3":
            return V3Credential(entry["user"], entry["auth_protocol"], entry["auth_key"],
                                entry["priv_protocol"], entry["priv_key"])
        return entry["username"], entry["password"]

    return resolve


async def _run(options):
    secrets = _read_json(options.secrets)
    collector_id, credential = collector_credential_file(options.credential_file)
    client = Client(options.base_url, collector_id, credential, ca_file=options.ca_file, experimental_v2=True)
    buffer = Buffer(options.buffer, max_bytes=options.buffer_max_bytes)
    devices = {"modbus_tcp": Counter(), "modbus_rtu_tcp": Counter()}
    servers, closers, published = [], [], {"informs": 0, "mqtt": 0}
    snmp_user = V3Credential(**{k: v for k, v in secrets["snmp_device"].items() if k != "type"})
    receiver = TrapReceiver(host="127.0.0.1", port=options.trap_port, v3_users=[(snmp_user, None)])
    poller = SnmpPoller(_credentials(options.secrets, "snmp_v3"))
    subscriber = MqttSubscriber(_credentials(options.secrets, "mqtt"), ca_file=options.mqtt_ca_file)
    adapters = {
        "MODBUS_TCP": ModbusTCP(),
        "MODBUS_RTU_TCP": ModbusRTUOverTCP(),
        "SNMP": poller,
        "SNMP_TRAP": ReceiverFeed(receiver),
        "MQTT": subscriber,
    }
    supervisor = Supervisor(client, buffer, adapters, refresh_seconds=3600)
    agent = _Agent()
    started = time.monotonic()
    publisher = None
    try:
        if options.mode != "send-only":
            tcp = await _modbus_tcp(devices["modbus_tcp"])
            rtu = await _modbus_rtu_gateway(devices["modbus_rtu_tcp"])
            servers += [tcp, rtu]
            ports = {"modbus_tcp": tcp.sockets[0].getsockname()[1], "modbus_rtu_tcp": rtu.sockets[0].getsockname()[1],
                     "snmp": await agent.start(snmp_user)}
            closers.append(agent.close)
            await receiver.start()
            closers.append(receiver.close)
            # Handshake: report the simulator ports, then wait for the caller to commission
            # endpoints at them and publish the assignments.
            if options.ports_out:
                _write_json(options.ports_out, ports)
            if options.wait_for:
                deadline = time.monotonic() + 120
                while not os.path.exists(options.wait_for):
                    if time.monotonic() > deadline:
                        raise SystemExit("The caller did not publish assignments in time.")
                    await asyncio.sleep(0.2)
                options.assignment += _read_json(options.wait_for)["assignments"]
            publisher = _publisher(secrets["mqtt_device"], options.mqtt_ca_file, options.mqtt_host, options.mqtt_port)
        if options.mode == "send-only":
            await supervisor.send_pending()
        else:
            # collect-only: apply and collect without delivery, so batches stay pending.
            runner = asyncio.create_task(
                supervisor.reconcile(options.assignment) if options.mode == "collect-only"
                else supervisor.run(options.assignment, send_interval=1))
            next_publish = 0.0
            while time.monotonic() - started < options.seconds and (
                    options.mode == "collect-only" or not runner.done()):
                now = time.monotonic()
                if now >= next_publish:
                    next_publish = now + 1
                    publisher.publish(options.mqtt_topic, json.dumps({"voltage": MQTT_VALUE}), qos=1)
                    published["mqtt"] += 1
                    if published["informs"] < options.informs:
                        published["informs"] += bool(await _inform(
                            receiver.address, snmp_user, options.trap_notification, options.trap_oid, TRAP_VALUE))
                    if options.stray_notification and not published.get("stray"):
                        published["stray"] = await _inform(
                            receiver.address, snmp_user, options.stray_notification, options.trap_oid, TRAP_VALUE)
                if options.mode == "full" and supervisor.sender["sent"] >= options.until_sent and all(
                        health.observations for health in supervisor.health.values()):
                    break
                await asyncio.sleep(0.2)
            supervisor.stop()
            await asyncio.gather(runner, return_exceptions=True)
    finally:
        if publisher is not None:
            publisher.loop_stop()
            publisher.disconnect()
        await supervisor.shutdown()
        for server in servers:
            server.close()
        for close in closers:
            close()
        poller.close()
        subscriber.close()
    report = supervisor.report()
    report["mode"] = options.mode
    report["devices"] = {name: vars(counter) for name, counter in devices.items()}
    report["devices"]["snmp_agent_requests"] = sorted(set(agent.__dict__.get("requests", [])))
    report["published"] = published
    report["receiver_dropped"] = receiver.dropped
    report["buffer"] = buffer.stats()
    buffer.connection.close()
    return report


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["full", "collect-only", "send-only"], default="full")
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--credential-file", required=True)
    parser.add_argument("--ca-file", required=True)
    parser.add_argument("--buffer", required=True)
    parser.add_argument("--buffer-max-bytes", type=int, default=128 * 1024**2)
    parser.add_argument("--secrets", required=True)
    parser.add_argument("--assignment", action="append", default=[])
    parser.add_argument("--ports-out")
    parser.add_argument("--wait-for")
    parser.add_argument("--trap-port", type=int, default=0)
    parser.add_argument("--trap-notification", default="1.3.6.1.4.1.20.1")
    parser.add_argument("--trap-oid", default="1.3.6.1.4.1.20.4")
    parser.add_argument("--informs", type=int, default=1)
    parser.add_argument("--stray-notification", help="Also send one inform the backend did not publish.")
    parser.add_argument("--mqtt-host", default="127.0.0.1")
    parser.add_argument("--mqtt-port", type=int, default=8883)
    parser.add_argument("--mqtt-ca-file")
    parser.add_argument("--mqtt-topic", default="meter/voltage")
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--until-sent", type=int, default=1)
    options = parser.parse_args(argv)
    print(json.dumps(asyncio.run(_run(options)), sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
