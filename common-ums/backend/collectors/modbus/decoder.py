import struct
from decimal import Decimal

FORMATS = {
    "UINT16": ">H",
    "INT16": ">h",
    "UINT32": ">I",
    "INT32": ">i",
    "FLOAT32": ">f",
    "FLOAT64": ">d",
}


def decode_registers(registers, mapping):
    raw = b"".join(int(value).to_bytes(2, "big") for value in registers)
    if mapping.word_order == "LITTLE" and len(raw) > 2:
        words = [raw[i : i + 2] for i in range(0, len(raw), 2)]
        raw = b"".join(reversed(words))
    if mapping.byte_order == "LITTLE":
        raw = b"".join(raw[i : i + 2][::-1] for i in range(0, len(raw), 2))
    fmt = FORMATS[mapping.data_type]
    size = struct.calcsize(fmt)
    value = struct.unpack(fmt, raw[:size])[0]
    if mapping.scale is not None:
        value = Decimal(str(value)) * mapping.scale
    if mapping.offset is not None:
        value = Decimal(str(value)) + mapping.offset
    return value
