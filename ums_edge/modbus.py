"""Read-only Modbus TCP transport for independent edge protocol adapters."""

import asyncio
import struct
from datetime import UTC, datetime
from uuid import UUID


class ModbusTCP:
    def __init__(self):
        self._lock = asyncio.Lock()

    async def read(self, configuration):
        if configuration.get("protocol") != "MODBUS_TCP" or configuration.get("read_only") is not True:
            raise ValueError("Modbus TCP requires explicit read-only configuration.")
        port = configuration["port"]
        unit = configuration["unit"]
        timeout = configuration["timeout_seconds"]
        points = configuration["points"]
        if (
            type(port) is not int or not 1 <= port <= 65535
            or type(unit) is not int or not 1 <= unit <= 247
            or type(timeout) not in (int, float) or not 0.1 <= timeout <= 60
            or not 1 <= len(points) <= 500
        ):
            raise ValueError("Invalid Modbus endpoint configuration.")
        mappings = []
        for point in points:
            fn, address = point["function"], point["address"]
            if type(fn) is not int or fn not in (3, 4) or type(address) is not int or not 0 <= address <= 65535:
                raise ValueError("Only bounded holding and input register reads are supported.")
            mappings.append((str(UUID(point["id"])), fn, address))
        async with self._lock, asyncio.timeout(timeout):
            reader, writer = await asyncio.open_connection(configuration["host"], port)
            try:
                result = []
                for identifier, (point_id, function, address) in enumerate(mappings, start=1):
                    writer.write(struct.pack(">HHHBBHH", identifier, 0, 6, unit, function, address, 1))
                    await writer.drain()
                    transaction, protocol, length, response_unit = struct.unpack(
                        ">HHHB", await reader.readexactly(7)
                    )
                    if (transaction, protocol, response_unit) != (identifier, 0, unit) or length not in (3, 5):
                        raise ValueError("Invalid Modbus response header.")
                    payload = await reader.readexactly(length - 1)
                    if length != 5 or payload[:2] != bytes((function, 2)):
                        raise ValueError("Modbus register read failed.")
                    result.append({
                        "point_id": point_id, "observed_at": datetime.now(UTC).isoformat(),
                        "quality": "GOOD", "value": int.from_bytes(payload[2:], "big"),
                    })
                return result
            finally:
                writer.close()
