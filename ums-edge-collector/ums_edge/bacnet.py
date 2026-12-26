"""Read-only BACnet/IP client: confirmed ReadProperty over BVLC original unicast.

Only the ReadProperty service (choice 12) is ever encoded, so the adapter cannot
write, command or reinitialize devices. Responses are matched by invoke ID and
source address, and decoded strictly; Error, Reject and Abort PDUs raise.
"""

import asyncio
import struct
from datetime import UTC, datetime
from uuid import UUID

READ_PROPERTY = 12
PRESENT_VALUE = 85
OBJECT_TYPES = {"analog-input": 0, "analog-output": 1, "analog-value": 2, "binary-input": 3,
                "binary-output": 4, "binary-value": 5, "multi-state-input": 13,
                "multi-state-value": 19}


def _context(tag, data):
    if len(data) > 4:
        raise ValueError("Context value too long.")
    return bytes([(tag << 4) | 0x08 | len(data)]) + data


def read_property_request(invoke_id, object_type, instance, prop=PRESENT_VALUE):
    if not 0 <= invoke_id <= 255 or not 0 <= instance < 2**22 or not 0 <= prop <= 4194303:
        raise ValueError("Invalid ReadProperty request.")
    object_id = struct.pack(">I", (object_type << 22) | instance)
    prop_bytes = prop.to_bytes(max(1, (prop.bit_length() + 7) // 8), "big")
    apdu = bytes([0x00, 0x05, invoke_id, READ_PROPERTY]) + _context(0, object_id) + _context(1, prop_bytes)
    npdu = bytes([0x01, 0x04])  # Version 1, expecting reply.
    body = npdu + apdu
    return struct.pack(">BBH", 0x81, 0x0A, 4 + len(body)) + body


def _tag(data, offset):
    first = data[offset]
    number, context, length = first >> 4, bool(first & 0x08), first & 0x07
    offset += 1
    if number == 15:
        raise ValueError("Extended tag numbers are not supported.")
    if length == 5:
        length = data[offset]
        offset += 1
        if length >= 254:
            raise ValueError("Long BACnet values are not supported.")
    return number, context, length, offset


def decode_read_property_ack(datagram, invoke_id):
    """Return the application value of a ReadProperty ComplexACK."""
    if len(datagram) < 6 or datagram[0] != 0x81 or struct.unpack(">H", datagram[2:4])[0] != len(datagram):
        raise ValueError("Invalid BVLC frame.")
    if datagram[1] not in (0x0A, 0x0B):
        raise ValueError("Unexpected BVLC function.")
    offset = 4
    if datagram[offset] != 0x01:
        raise ValueError("Unsupported NPDU version.")
    control = datagram[offset + 1]
    offset += 2
    if control & 0x80:
        raise ValueError("Network-layer messages are not application responses.")
    if control & 0x20:  # Destination present: DNET, DLEN, DADR, then hop count.
        offset += 3 + datagram[offset + 2] + 1
    if control & 0x08:  # Source present: SNET, SLEN, SADR.
        offset += 3 + datagram[offset + 2]
    pdu = datagram[offset]
    kind = pdu >> 4
    if kind == 5:
        raise ValueError("BACnet error response.")
    if kind in (6, 7):
        raise ValueError("BACnet request rejected or aborted.")
    if kind != 3 or pdu & 0x0C:
        raise ValueError("Expected an unsegmented ComplexACK.")
    if datagram[offset + 1] != invoke_id or datagram[offset + 2] != READ_PROPERTY:
        raise ValueError("Response does not match the request.")
    offset += 3
    # Skip context tags 0 (object), 1 (property) and optional 2 (array index).
    while datagram[offset] != 0x3E:
        number, context, length, offset = _tag(datagram, offset)
        if not context or number > 2:
            raise ValueError("Unexpected ReadProperty acknowledgment content.")
        offset += length
    offset += 1
    number, context, length, offset = _tag(datagram, offset)
    if not context and number == 1:  # Boolean: the value is the length field; no content.
        if length > 1 or datagram[offset:offset + 1] != b"\x3F":
            raise ValueError("Malformed boolean value.")
        return bool(length)
    raw = datagram[offset:offset + length]
    if context or len(raw) != length or datagram[offset + length:offset + length + 1] != b"\x3F":
        raise ValueError("Malformed property value.")
    if number == 2:
        return int.from_bytes(raw, "big")
    if number == 3:
        return int.from_bytes(raw, "big", signed=True)
    if number == 4 and length == 4:
        return struct.unpack(">f", raw)[0]
    if number == 5 and length == 8:
        return struct.unpack(">d", raw)[0]
    if number == 9:
        return int.from_bytes(raw, "big")
    raise ValueError("Unsupported BACnet value type.")


class _Protocol(asyncio.DatagramProtocol):
    def __init__(self, peer):
        self.peer, self.waiting = peer, {}

    def datagram_received(self, data, address):
        if address[:2] != self.peer:
            return  # Ignore traffic from any other host.
        # One request is outstanding at a time; any reply from the device settles it.
        for invoke_id, future in self.waiting.items():
            if not future.done():
                try:
                    future.set_result(decode_read_property_ack(data, invoke_id))
                except (ValueError, IndexError, struct.error) as exc:
                    future.set_exception(ValueError(f"Invalid BACnet response: {exc}"))

    def error_received(self, exc):
        for future in self.waiting.values():
            if not future.done():
                future.set_exception(exc)


class BACnetIP:
    def __init__(self):
        self._lock = asyncio.Lock()

    async def read(self, configuration):
        if configuration.get("protocol") != "BACNET_IP" or configuration.get("read_only") is not True:
            raise ValueError("BACnet/IP requires explicit read-only configuration.")
        port, timeout, points = (
            configuration["port"], configuration["timeout_seconds"], configuration["points"]
        )
        if (type(port) is not int or not 1 <= port <= 65535
                or type(timeout) not in (int, float) or not 0.1 <= timeout <= 60
                or not 1 <= len(points) <= 255):
            raise ValueError("Invalid BACnet/IP endpoint configuration.")
        parsed = []
        for point in points:
            object_type, instance = point["object_type"], point["instance"]
            if object_type not in OBJECT_TYPES or type(instance) is not int or not 0 <= instance < 2**22:
                raise ValueError("Unsupported BACnet object.")
            parsed.append((str(UUID(point["id"])), OBJECT_TYPES[object_type], instance))
        loop = asyncio.get_running_loop()
        peer = (configuration["host"], port)
        async with self._lock, asyncio.timeout(timeout):
            transport, protocol = await loop.create_datagram_endpoint(lambda: _Protocol(peer), remote_addr=peer)
            try:
                result = []
                for invoke_id, (point_id, object_type, instance) in enumerate(parsed):
                    future = loop.create_future()
                    protocol.waiting = {invoke_id: future}
                    transport.sendto(read_property_request(invoke_id, object_type, instance))
                    value = await future
                    result.append({"point_id": point_id, "observed_at": datetime.now(UTC).isoformat(),
                                   "quality": "GOOD", "value": value})
                return result
            finally:
                transport.close()
