from types import SimpleNamespace

from collectors.mqtt.decoder import decode_message


def test_json_path():
    mapping = SimpleNamespace(payload_type="JSON", value_path="$.voltage", scale=None, offset=None)
    assert decode_message(b'{"voltage":230.5}', mapping) == 230.5
