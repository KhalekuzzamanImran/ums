"""Deterministic Modbus TCP simulator for disposable distributed qualification.

Answers function 3 (read holding registers) with fixed FLOAT32 values. While
/qualification/modbus.hold exists, responses wait until /qualification/modbus.release
appears, so the driver can expire the poll attempt while a real collector
worker is inside its Modbus read. Only standard-library code is used; it runs
on the isolated qualification network and never contacts real equipment.
"""

import asyncio
import struct
import time
from pathlib import Path

EXCHANGE = Path("/qualification")
HOLD, RELEASE = EXCHANGE / "modbus.hold", EXCHANGE / "modbus.release"
# Register address -> FLOAT32 value (big-endian words, as configured in the mappings).
VALUES = {100: 55.0, 102: 7.0}


def registers(address, count):
    words = []
    for offset in range(0, count, 2):
        value = VALUES.get(address + offset, 0.0)
        high, low = struct.unpack(">HH", struct.pack(">f", value))
        words.extend((high, low))
    return words[:count]


async def held():
    deadline = time.monotonic() + 120
    while HOLD.exists() and not RELEASE.exists() and time.monotonic() < deadline:
        await asyncio.sleep(0.2)


async def serve(reader, writer):
    try:
        while True:
            header = await reader.readexactly(7)
            transaction, protocol, length, unit = struct.unpack(">HHHB", header)
            pdu = await reader.readexactly(length - 1)
            function = pdu[0]
            if function != 3 or len(pdu) != 5:
                response = struct.pack(">BB", function | 0x80, 1)
            else:
                address, count = struct.unpack(">HH", pdu[1:5])
                words = registers(address, count)
                response = struct.pack(f">BB{len(words)}H", 3, 2 * len(words), *words)
            await held()
            frame = struct.pack(">HHHB", transaction, protocol, len(response) + 1, unit)
            writer.write(frame + response)
            await writer.drain()
    except (asyncio.IncompleteReadError, ConnectionError):
        pass
    finally:
        writer.close()


async def main():
    server = await asyncio.start_server(serve, "0.0.0.0", 5020)  # noqa: S104 - isolated network
    print("modbus simulator listening on 5020", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
