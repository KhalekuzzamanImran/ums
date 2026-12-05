"""Parse the existing backend offline activation request without trusting it."""

import json
from uuid import UUID


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate activation field.")
        result[key] = value
    return result


def parse_request(raw):
    if not 1 <= len(raw) <= 4096:
        raise ValueError("Invalid activation request length.")
    try:
        data = json.loads(raw, object_pairs_hook=unique_fields)
        if not isinstance(data, dict) or set(data) != {
            "version", "operation", "installation_id", "tenant_id", "last_sequence"
        } or type(data["version"]) is not int or data["version"] != 1:
            raise ValueError("Unknown activation request contract.")
        for field in ("tenant_id", "installation_id"):
            if not isinstance(data[field], str) or str(UUID(data[field])) != data[field]:
                raise ValueError("Invalid binding UUID.")
        sequence = data["last_sequence"]
        if data["operation"] == "activate" and sequence is None:
            return data
        if data["operation"] == "renew" and type(sequence) is int and 1 <= sequence < 2**53:
            return data
    except (TypeError, UnicodeDecodeError, RecursionError) as exc:
        raise ValueError("Invalid activation request.") from exc
    raise ValueError("Invalid activation operation or sequence.")
