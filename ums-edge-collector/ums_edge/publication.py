"""Translate backend-published Modbus, SNMP and MQTT assignments into adapter configuration.

The backend (protocol-configuration route, OpenAPI v1.24.0-rc.1) publishes each commissioned
endpoint with its reviewed options, a credential reference and measurement mappings. A
document is translated only when the installed adapter can honor it exactly; otherwise
``Unsupported`` is raised and the revision is never acknowledged, so the backend keeps the
previous acknowledged revision current. Nothing here invents a value, unit or credential.

Values are decoded to the raw engineering number the mapping declares. The backend alone
applies the published scale and offset, exactly once.

SNMP_TRAP assignments (events route, OpenAPI v1.24.0-rc.2) are not polled: receiver events
for the published sender and notifications are normalized, spooled durably with a fixed
event ID, and submitted against the acknowledged revision.
"""

import ipaddress
import re
import struct
from uuid import UUID, uuid4

POLLING = {"MODBUS_TCP", "MODBUS_RTU", "MODBUS_RTU_TCP", "SNMP"}
FORMATS = {"UINT16": ">H", "INT16": ">h", "UINT32": ">I", "INT32": ">i", "FLOAT32": ">f", "FLOAT64": ">d"}
FIELD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
MQTT_DRAIN_SECONDS = 5
EVENT_DRAIN_SECONDS = 5
SYS_UPTIME = "1.3.6.1.2.1.1.3.0"
TRAP_OID = "1.3.6.1.6.3.1.1.4.1.0"
TRAP_ENTERPRISE = "1.3.6.1.6.3.1.1.4.3.0"
OID = re.compile(r"^[0-2](\.(0|[1-9][0-9]{0,9})){1,127}$")
INTEGER = re.compile(r"^-?(0|[1-9][0-9]{0,18})$")


class Unsupported(ValueError):
    """The published configuration asks for something this collector cannot do read-only."""


def decode_registers(registers, data_type, byte_order, word_order):
    """Decode Modbus registers exactly as the backend's in-process decoder does."""
    raw = b"".join(int(value).to_bytes(2, "big") for value in registers)
    if word_order == "LITTLE" and len(raw) > 2:
        raw = b"".join(reversed([raw[i:i + 2] for i in range(0, len(raw), 2)]))
    if byte_order == "LITTLE":
        raw = b"".join(raw[i:i + 2][::-1] for i in range(0, len(raw), 2))
    fmt = FORMATS[data_type]
    return struct.unpack(fmt, raw[:struct.calcsize(fmt)])[0]


def _require(condition, message):
    if not condition:
        raise Unsupported(message)


def _interval(document):
    collection = document.get("collection") or {}
    interval, timeout = collection.get("interval_seconds"), collection.get("timeout_seconds")
    _require(type(interval) is int and 1 <= interval <= 86400, "Invalid collection interval.")
    _require(type(timeout) in (int, float) and 0.1 <= timeout <= 60, "Invalid collection timeout.")
    return interval, timeout


def _numeric_points(document):
    points = document.get("points") or []
    _require(1 <= len(points) <= 500, "Expected 1 to 500 points.")
    for point in points:
        UUID(point["id"])
        _require(point.get("kind") == "NUMERIC", "Only numeric measurements are collected at the edge.")
    return points


def _modbus(document, protocol):
    options = document["options"]
    interval, timeout = _interval(document)
    unit = options.get("unit_id")
    _require(type(unit) is int and 1 <= unit <= 247, "Unsupported Modbus unit identifier.")
    points, decoders = [], {}
    for point in _numeric_points(document):
        count, data_type = point.get("register_count"), point.get("data_type")
        _require(data_type in FORMATS and count == struct.calcsize(FORMATS[data_type]) // 2,
                 "Unsupported Modbus register mapping.")
        _require(point.get("function_code") in (3, 4), "Only holding and input register reads.")
        _require(point.get("byte_order") in ("BIG", "LITTLE") and point.get("word_order") in ("BIG", "LITTLE"),
                 "Unsupported Modbus byte or word order.")
        points.append({"id": point["id"], "function": point["function_code"], "address": point["address"],
                       "count": count})
        decoders[point["id"]] = (data_type, point["byte_order"], point["word_order"])
    configuration = {"protocol": protocol, "read_only": True, "unit": unit, "timeout_seconds": float(timeout),
                     "points": points}
    if protocol == "MODBUS_RTU":
        _require(document.get("port") is None, "Serial RTU has no network port.")
        configuration.update(serial_port=document["address"], baud_rate=options.get("baud_rate"),
                             parity=options.get("parity"), stop_bits=options.get("stop_bits"),
                             host=f"serial:{document['address']}", port=0)
    else:
        configuration.update(host=document["address"], port=document["port"])

    def transform(rows):
        decoded = []
        for row in rows:
            registers = row["value"] if isinstance(row["value"], list) else [row["value"]]
            decoded.append({**row, "value": decode_registers(registers, *decoders[row["point_id"]])})
        return decoded

    return configuration, interval, transform


def _snmp(document):
    options = document["options"]
    interval, timeout = _interval(document)
    retries = options.get("retries")
    _require(options.get("version") in ("2c", "3"), "Unsupported SNMP version.")
    _require(timeout <= 30 and type(retries) is int and 0 <= retries <= 5, "SNMP timing exceeds collector limits.")
    _require(isinstance(document.get("credential_ref"), str), "SNMP needs a credential reference.")
    points = [{"id": point["id"], "oid": point["oid"]} for point in _numeric_points(document)]
    return {
        "protocol": "SNMP", "read_only": True, "host": document["address"], "port": document["port"],
        "version": "v3" if options["version"] == "3" else "v2c", "timeout_seconds": float(timeout),
        "retries": retries, "credential_ref": document["credential_ref"], "points": points,
    }, interval, None


def _mqtt(document):
    options = document["options"]
    _require(options.get("tls_enabled") is True, "MQTT requires TLS.")
    keepalive = options.get("keepalive_seconds")
    _require(type(keepalive) is int and 10 <= keepalive <= 600, "MQTT keepalive exceeds collector limits.")
    _require(isinstance(document.get("credential_ref"), str), "MQTT needs a credential reference.")
    delivery = options.get("delivery") or {}
    _require(delivery.get("qos", 1) in (0, 1), "Unsupported MQTT QoS.")
    points = []
    for point in _numeric_points(document):
        field = (point.get("value_path") or "").removeprefix("$.")
        _require(point.get("payload_type") == "JSON" and FIELD.fullmatch(field), "Unsupported MQTT value path.")
        _require(point.get("timestamp_path") in (None, "", "ts", "$.ts") and not point.get("quality_path"),
                 "Unsupported MQTT timestamp or quality path.")
        points.append({"id": point["id"], "topic": point["topic_filter"], "field": field})
    return {
        "protocol": "MQTT", "read_only": True, "host": document["address"], "port": document["port"],
        "tls": True, "qos": delivery.get("qos", 1), "keepalive_seconds": keepalive,
        "retained": "accept" if delivery.get("allow_retained") else "ignore",
        "client_id": f"ums-{document['assignment_id']}", "credential_ref": document["credential_ref"],
        "points": points,
    }, MQTT_DRAIN_SECONDS, None


def _trap(document):
    options = document["options"]
    _require(options.get("version") in ("2c", "3"), "Unsupported SNMP notification version.")
    _require(isinstance(options.get("receiver"), str) and options["receiver"], "A receiver is required.")
    _require(isinstance(document.get("credential_ref"), str), "SNMP notifications need a credential reference.")
    notifications = set()
    for item in options.get("notifications") or ():
        pair = (item["enterprise_oid"], item["notification_oid"])
        _require(all(OID.fullmatch(oid) for oid in pair), "Invalid notification OID.")
        notifications.add(pair)
    _require(notifications, "No notifications are published.")
    source = str(ipaddress.ip_address(document["address"]))
    configuration = {
        "protocol": "SNMP_TRAP", "read_only": True, "events": True, "host": source,
        "port": document["port"], "receiver": options["receiver"],
        "credential_ref": document["credential_ref"], "notifications": sorted(notifications),
    }
    return configuration, EVENT_DRAIN_SECONDS, lambda raw: normalize_traps(raw, configuration)


def _enterprise(notification_oid):
    # RFC 3584 section 3.2: an SNMPv1-style notification ends in .0.<specific-trap>.
    arcs = notification_oid.split(".")
    return ".".join(arcs[:-2] if len(arcs) > 2 and arcs[-2] == "0" else arcs[:-1])


def _value(text):
    return int(text) if INTEGER.fullmatch(text) else text


def normalize_trap(event, configuration):
    """Map one receiver event to the backend event contract, or None if not published.

    The receiver already authenticated the sender. Unpublished sources or notifications,
    and truncated binding lists, are not forwarded: the backend would refuse them and no
    value is invented to fill a gap.
    """
    host, _, port = event["source"].rpartition(":")
    if str(ipaddress.ip_address(host.strip("[]"))) != configuration["host"] or event.get("truncated"):
        return None
    bindings = {binding["oid"]: binding["value"] for binding in event["bindings"]}
    notification = bindings.get(TRAP_OID)
    if notification is None or not OID.fullmatch(notification):
        return None
    enterprise = bindings.get(TRAP_ENTERPRISE) or _enterprise(notification)
    if [enterprise, notification] not in [list(pair) for pair in configuration["notifications"]]:
        return None
    varbinds = {
        oid: _value(value) for oid, value in bindings.items()
        if oid not in (SYS_UPTIME, TRAP_OID, TRAP_ENTERPRISE) and OID.fullmatch(oid)
    }
    return {
        # Fixed when spooled, so a resubmitted batch is deduplicated by the backend.
        "event_id": str(uuid4()), "source_ip": configuration["host"], "source_port": int(port),
        "enterprise_oid": enterprise, "notification_oid": notification,
        "varbinds": varbinds, "observed_at": event["received_at"],
    }


def normalize_traps(events, configuration):
    return [item for item in (normalize_trap(event, configuration) for event in events) if item]


def protocol_configuration(document):
    """Return (adapter configuration, interval seconds, row transform or None)."""
    _require(document.get("read_only") is True and document.get("version") == 2, "Only read-only v2 publications.")
    protocol = document.get("protocol")
    try:
        if protocol in ("MODBUS_TCP", "MODBUS_RTU", "MODBUS_RTU_TCP"):
            return _modbus(document, protocol)
        if protocol == "SNMP":
            return _snmp(document)
        if protocol == "MQTT":
            return _mqtt(document)
        if protocol == "SNMP_TRAP":
            return _trap(document)
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, Unsupported):
            raise
        raise Unsupported(f"Malformed {protocol} publication: {exc}") from exc
    raise Unsupported(f"The backend publication protocol {protocol} is not supported.")
