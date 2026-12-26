from decimal import Decimal
from types import SimpleNamespace

from collectors.modbus.decoder import decode_registers


def test_uint16_scale():
    mapping = SimpleNamespace(
        data_type="UINT16", word_order="BIG", byte_order="BIG", scale=Decimal("0.1"), offset=None
    )
    assert decode_registers([2304], mapping) == Decimal("230.4")
