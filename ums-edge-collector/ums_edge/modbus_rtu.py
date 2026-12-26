"""Read-only Modbus RTU framing, shared by RTU over TCP and serial RTU transports.

Only function 3 (holding registers) and 4 (input registers) are ever encoded, so the
adapters cannot write to equipment. Every response is checked for unit, function,
byte count and CRC-16 before any value is used.
"""

import asyncio
import struct
from datetime import UTC, datetime
from uuid import UUID

READ_FUNCTIONS = (3, 4)
EXCEPTIONS = {1: "illegal function", 2: "illegal data address", 3: "illegal data value",
              4: "server device failure", 6: "server device busy"}


def crc16(frame: bytes) -> int:
    crc = 0xFFFF
    for byte in frame:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def read_request(unit: int, function: int, address: int, count: int = 1) -> bytes:
    if function not in READ_FUNCTIONS:
        raise ValueError("Only register reads are permitted.")
    if not 1 <= unit <= 247 or not 0 <= address <= 65535 or not 1 <= count <= 125:
        raise ValueError("Invalid Modbus RTU read request.")
    body = struct.pack(">BBHH", unit, function, address, count)
    return body + struct.pack("<H", crc16(body))


async def read_response(reader, unit: int, function: int, count: int) -> list[int]:
    """Read one RTU response frame from a stream and return its registers."""
    head = await reader.readexactly(3)
    response_unit, response_function, third = head
    if response_unit != unit:
        raise ValueError("Response from an unexpected unit.")
    if response_function == function | 0x80:
        tail = await reader.readexactly(2)
        _check(head + tail)
        raise ValueError(f"Modbus exception: {EXCEPTIONS.get(third, third)}.")
    if response_function != function or third != 2 * count:
        raise ValueError("Unexpected Modbus RTU response shape.")
    rest = await reader.readexactly(third + 2)
    frame = head + rest
    _check(frame)
    return list(struct.unpack(f">{count}H", frame[3:-2]))


def _check(frame: bytes) -> None:
    if struct.unpack("<H", frame[-2:])[0] != crc16(frame[:-2]):
        raise ValueError("Modbus RTU CRC mismatch.")


def _points(configuration, protocol):
    if configuration.get("protocol") != protocol or configuration.get("read_only") is not True:
        raise ValueError(f"{protocol} requires explicit read-only configuration.")
    unit, timeout, points = (
        configuration["unit"], configuration["timeout_seconds"], configuration["points"]
    )
    if (type(unit) is not int or not 1 <= unit <= 247
            or type(timeout) not in (int, float) or not 0.1 <= timeout <= 60
            or not 1 <= len(points) <= 500):
        raise ValueError("Invalid Modbus RTU endpoint configuration.")
    parsed = []
    for point in points:
        function, address = point["function"], point["address"]
        count = point.get("count", 1)
        if (type(function) is not int or function not in READ_FUNCTIONS
                or type(address) is not int or not 0 <= address <= 65535
                or type(count) is not int or not 1 <= count <= 125):
            raise ValueError("Only bounded holding and input register reads are supported.")
        parsed.append((str(UUID(point["id"])), function, address, count))
    return unit, timeout, parsed


async def _poll(reader, writer, unit, points):
    result = []
    for point_id, function, address, count in points:
        writer.write(read_request(unit, function, address, count))
        await writer.drain()
        registers = await read_response(reader, unit, function, count)
        value = registers[0] if count == 1 else registers
        result.append({"point_id": point_id, "observed_at": datetime.now(UTC).isoformat(),
                       "quality": "GOOD", "value": value})
    return result


class ModbusRTUOverTCP:
    """RTU frames carried over a TCP connection (for example a serial gateway)."""

    def __init__(self):
        self._lock = asyncio.Lock()

    async def read(self, configuration):
        unit, timeout, points = _points(configuration, "MODBUS_RTU_TCP")
        port = configuration["port"]
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Invalid Modbus RTU over TCP port.")
        async with self._lock, asyncio.timeout(timeout):
            reader, writer = await asyncio.open_connection(configuration["host"], port)
            try:
                return await _poll(reader, writer, unit, points)
            finally:
                writer.close()


class ModbusRTU:
    """Serial RTU over an injected stream opener.

    ``open_serial(configuration)`` must return an asyncio (reader, writer) pair for the
    configured port alias. No serial driver is bundled: the deployment supplies one.
    """

    def __init__(self, open_serial=None):
        self._open = open_serial
        self._lock = asyncio.Lock()

    async def read(self, configuration):
        unit, timeout, points = _points(configuration, "MODBUS_RTU")
        if self._open is None:
            raise RuntimeError("No serial transport is configured for Modbus RTU.")
        async with self._lock, asyncio.timeout(timeout):
            reader, writer = await self._open(configuration)
            try:
                return await _poll(reader, writer, unit, points)
            finally:
                writer.close()
