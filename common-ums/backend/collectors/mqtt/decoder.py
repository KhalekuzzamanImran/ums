import json
from decimal import Decimal

from collectors.common.base import CollectorDecodeError


def extract_path(payload, path):
    if not path:
        return payload
    node = payload
    for part in path.removeprefix("$.").split("."):
        if isinstance(node, dict) and part in node:
            node = node[part]
        else:
            raise CollectorDecodeError(f"MQTT payload path not found: {path}")
    return node


def decode_message(raw_payload: bytes, mapping):
    try:
        if mapping.payload_type == "JSON":
            payload = json.loads(raw_payload.decode("utf-8"))
            value = extract_path(payload, mapping.value_path)
        else:
            value = raw_payload.decode("utf-8")
        if mapping.scale is not None:
            value = Decimal(str(value)) * mapping.scale
        if mapping.offset is not None:
            value = Decimal(str(value)) + mapping.offset
        return value
    except (ValueError, UnicodeDecodeError, TypeError) as exc:
        raise CollectorDecodeError("Invalid MQTT payload") from exc
