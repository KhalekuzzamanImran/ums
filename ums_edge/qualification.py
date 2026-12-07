"""Synthetic-integration runner for the four-application scenario (Track E).

Runs the production collector code (``Client`` with verified TLS, ``Supervisor``,
``BACnetIP``, the durable ``Buffer``) against a real backend URL. The only stand-in is
the field device: a loopback BACnet/IP responder in this process that answers
present-value ReadProperty with fixed synthetic values (``20.5 + instance``). It never
contacts real equipment and answers nothing but ReadProperty.

Modes:

- ``full``: retrieve, validate and acknowledge each assignment, collect and send until
  ``--until-sent`` batches are confirmed by durable receipts (or ``--seconds`` passes);
- ``collect-only``: retrieve, acknowledge and collect for ``--seconds`` without sending,
  so batches stay pending in the buffer;
- ``send-only``: no configuration retrieval or collection; drain the buffer once.

The run's health report is printed as one JSON document on stdout.
"""

import argparse
import asyncio
import json
import struct
import sys
import time
from pathlib import Path

from .bacnet import BACnetIP
from .runtime import Buffer, Client
from .supervisor import Supervisor

OBJECT_TYPES = {0: "analog-input", 1: "analog-output", 2: "analog-value"}


def synthetic_value(instance):
    return 20.5 + instance  # exactly representable as a BACnet REAL


def _ack(invoke_id, object_id, value):
    apdu = (bytes([0x30, invoke_id, 12]) + b"\x0c" + object_id + b"\x19\x55" + b"\x3e"
            + b"\x44" + struct.pack(">f", value) + b"\x3f")
    body = bytes([0x01, 0x00]) + apdu
    return struct.pack(">BBH", 0x81, 0x0A, 4 + len(body)) + body


class SyntheticDevice(asyncio.DatagramProtocol):
    """Answers confirmed ReadProperty(present-value) for analog objects; ignores all else."""

    def __init__(self):
        self.requests = 0
        self.ignored = 0

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, address):
        # BVLC(4) NPDU(01 04) APDU: 00 05 <invoke> 0c | 0c <object id(4)> | 19 55
        if (len(data) != 17 or data[:2] != b"\x81\x0a" or data[4:6] != b"\x01\x04"
                or data[6] != 0x00 or data[9] != 0x0C or data[10] != 0x0C or data[15:17] != b"\x19\x55"):
            self.ignored += 1
            return
        object_id = data[11:15]
        raw = int.from_bytes(object_id, "big")
        object_type, instance = raw >> 22, raw & 0x3FFFFF
        if object_type not in OBJECT_TYPES:
            self.ignored += 1
            return
        self.requests += 1
        self.transport.sendto(_ack(data[8], object_id, synthetic_value(instance)), address)


def _credential(path):
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    token = document["token"]
    return document["collector"], (lambda: token)


async def _run(options):
    collector_id, credential = _credential(options.credential_file)
    client = Client(options.base_url, collector_id, credential, ca_file=options.ca_file, experimental_v2=True)
    buffer = Buffer(options.buffer)
    loop = asyncio.get_running_loop()
    transport, device = None, SyntheticDevice()
    if options.mode != "send-only":
        transport, _ = await loop.create_datagram_endpoint(
            lambda: device, local_addr=("127.0.0.1", options.simulate_port))
    supervisor = Supervisor(client, buffer, {"BACNET_IP": BACnetIP()}, refresh_seconds=3600)
    started = time.monotonic()
    try:
        if options.mode == "send-only":
            await supervisor.send_pending()
        elif options.mode == "collect-only":
            await supervisor.reconcile(options.assignment)
            await asyncio.sleep(options.seconds)
        else:
            runner = asyncio.create_task(supervisor.run(options.assignment, send_interval=1))
            while (time.monotonic() - started < options.seconds and not runner.done()
                   and supervisor.sender["sent"] < options.until_sent):
                await asyncio.sleep(0.2)
            supervisor.stop()
            await asyncio.gather(runner, return_exceptions=True)
    finally:
        await supervisor.shutdown()
        if transport:
            transport.close()
    report = supervisor.report()
    report["mode"] = options.mode
    report["device"] = {"requests": device.requests, "ignored": device.ignored}
    buffer.connection.close()
    return report


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["full", "collect-only", "send-only"], default="full")
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--credential-file", required=True)
    parser.add_argument("--ca-file", required=True)
    parser.add_argument("--buffer", required=True)
    parser.add_argument("--assignment", action="append", default=[])
    parser.add_argument("--simulate-port", type=int, default=0)
    parser.add_argument("--seconds", type=float, default=30)
    parser.add_argument("--until-sent", type=int, default=2)
    options = parser.parse_args(argv)
    if options.mode != "send-only" and (not options.assignment or not options.simulate_port):
        parser.error("Collection needs --assignment and --simulate-port.")
    print(json.dumps(asyncio.run(_run(options)), sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
