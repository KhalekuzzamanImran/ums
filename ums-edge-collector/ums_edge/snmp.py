"""Read-only SNMP polling and an independent SNMP notification receiver.

Polling sends only GET requests (no SET, no GETNEXT walks). SNMPv3 is the default:
``authNoPriv`` or ``authPriv`` with SHA-1/SHA-2 authentication and AES privacy.
SNMPv2c is available only when the deployment explicitly allows it; SNMPv1, MD5 and
DES are refused. Secrets never appear in the published configuration: points refer
to a ``credential_ref`` that an injected provider resolves from the local secret store.

Unavailable OIDs, wrong types and mismatched response bindings are reported as point
diagnostics; no value is invented for them. Built on pysnmp (LeXtudio, maintained).
"""

import asyncio
import ipaddress
import re
import socket
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

from pysnmp.entity import config as snmp_config
from pysnmp.entity import engine as snmp_engine
from pysnmp.entity.rfc3413 import ntfrcv
from pysnmp.hlapi.v3arch.asyncio import (
    CommunityData,
    ContextData,
    ObjectIdentity,
    ObjectType,
    SnmpEngine,
    UdpTransportTarget,
    UsmUserData,
    get_cmd,
    usmAesCfb128Protocol,
    usmAesCfb192Protocol,
    usmAesCfb256Protocol,
    usmHMAC128SHA224AuthProtocol,
    usmHMAC192SHA256AuthProtocol,
    usmHMAC256SHA384AuthProtocol,
    usmHMAC384SHA512AuthProtocol,
    usmHMACSHAAuthProtocol,
    usmNoPrivProtocol,
)
from pysnmp.carrier.asyncio.dgram import udp
from pysnmp.proto import rfc1902, rfc1905

AUTH = {
    "SHA": usmHMACSHAAuthProtocol,
    "SHA224": usmHMAC128SHA224AuthProtocol,
    "SHA256": usmHMAC192SHA256AuthProtocol,
    "SHA384": usmHMAC256SHA384AuthProtocol,
    "SHA512": usmHMAC384SHA512AuthProtocol,
}
PRIVACY = {"AES128": usmAesCfb128Protocol, "AES192": usmAesCfb192Protocol, "AES256": usmAesCfb256Protocol}
OID = re.compile(r"^1(\.(0|[1-9][0-9]{0,9})){2,127}$")
MAX_POINTS = 500
MAX_VARBINDS = 32  # per GET request; keeps responses below common agent tooBig limits

NUMERIC = (rfc1902.Integer32, rfc1902.Integer, rfc1902.Counter32, rfc1902.Counter64,
           rfc1902.Gauge32, rfc1902.Unsigned32, rfc1902.TimeTicks)
MISSING = (rfc1905.NoSuchObject, rfc1905.NoSuchInstance, rfc1905.EndOfMibView)


class SnmpError(Exception):
    """Base class; ``kind`` is a stable classification for diagnostics and health."""

    kind = "ERROR"


class SnmpTimeout(SnmpError):
    kind = "TIMEOUT"


class SnmpAuthenticationError(SnmpError):
    kind = "AUTHENTICATION"


class SnmpProtocolError(SnmpError):
    kind = "PROTOCOL"


class SnmpConfigurationError(SnmpError, ValueError):
    kind = "CONFIGURATION"


AUTH_INDICATIONS = ("unknown usm user", "unknown user", "digest", "unknown engine", "decrypt",
                    "security level", "time window", "authentication")


@dataclass(frozen=True)
class V3Credential:
    user: str
    auth_protocol: str
    auth_key: str = field(repr=False)
    priv_protocol: str | None = None
    priv_key: str | None = field(default=None, repr=False)

    def __post_init__(self):
        if not 1 <= len(self.user) <= 32:
            raise SnmpConfigurationError("Invalid SNMPv3 user name.")
        if self.auth_protocol not in AUTH:
            raise SnmpConfigurationError("Unsupported SNMPv3 authentication protocol.")
        if len(self.auth_key) < 8 or (self.priv_protocol and len(self.priv_key or "") < 8):
            raise SnmpConfigurationError("SNMPv3 keys must be at least eight characters.")
        if self.priv_protocol is not None and self.priv_protocol not in PRIVACY:
            raise SnmpConfigurationError("Unsupported SNMPv3 privacy protocol.")


@dataclass(frozen=True)
class Community:
    community: str = field(repr=False)


def _validate_host(host):
    if not isinstance(host, str) or not 1 <= len(host) <= 253:
        raise SnmpConfigurationError("Invalid SNMP host.")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9-]{0,62})(\.[A-Za-z0-9]([A-Za-z0-9-]{0,62}))*", host):
            raise SnmpConfigurationError("Invalid SNMP host.") from None
    return host


def parse_configuration(configuration, *, allow_v2c=False):
    if configuration.get("protocol") != "SNMP" or configuration.get("read_only") is not True:
        raise SnmpConfigurationError("SNMP requires explicit read-only configuration.")
    version = configuration.get("version")
    if version not in ("v3", "v2c") or (version == "v2c" and not allow_v2c):
        raise SnmpConfigurationError("SNMP version is not approved for this collector.")
    port, timeout, retries = configuration.get("port", 161), configuration.get("timeout_seconds"), configuration.get("retries")
    if (type(port) is not int or not 1 <= port <= 65535
            or type(timeout) not in (int, float) or not 0.1 <= timeout <= 30
            or type(retries) is not int or not 0 <= retries <= 5):
        raise SnmpConfigurationError("Invalid SNMP endpoint timing.")
    reference = configuration.get("credential_ref")
    if not isinstance(reference, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", reference):
        raise SnmpConfigurationError("A credential reference is required.")
    points = configuration.get("points")
    if not isinstance(points, list) or not 1 <= len(points) <= MAX_POINTS:
        raise SnmpConfigurationError("Expected 1 to 500 points.")
    mappings, seen = [], set()
    for point in points:
        oid = point.get("oid")
        if not isinstance(oid, str) or not OID.fullmatch(oid) or oid in seen:
            raise SnmpConfigurationError("Points need distinct numeric OIDs.")
        seen.add(oid)
        mappings.append((str(UUID(point["id"])), oid))
    return {
        "host": _validate_host(configuration.get("host")), "port": port, "version": version,
        "timeout": float(timeout), "retries": retries, "credential_ref": reference, "points": mappings,
    }


def _security(version, credential):
    if version == "v2c":
        if not isinstance(credential, Community) or not 1 <= len(credential.community) <= 64:
            raise SnmpConfigurationError("SNMPv2c needs a community credential.")
        return CommunityData(credential.community, mpModel=1)
    if not isinstance(credential, V3Credential):
        raise SnmpConfigurationError("SNMPv3 needs a user credential.")
    return UsmUserData(
        credential.user,
        authKey=credential.auth_key,
        privKey=credential.priv_key if credential.priv_protocol else None,
        authProtocol=AUTH[credential.auth_protocol],
        privProtocol=PRIVACY[credential.priv_protocol] if credential.priv_protocol else usmNoPrivProtocol,
    )


def convert(value):
    """Return a numeric value, or None for types that cannot be a measurement."""
    if isinstance(value, NUMERIC):
        return int(value)
    if isinstance(value, rfc1902.OctetString):
        text = bytes(value).decode("ascii", "strict") if value.isValue else ""
        if re.fullmatch(r"-?\d{1,15}(\.\d{1,15})?", text.strip()):
            return float(text) if "." in text else int(text)
    return None


class SnmpPoller:
    """Read-only SNMP GET adapter. One engine per poller; reads are serialized per endpoint."""

    def __init__(self, credentials, *, allow_v2c=False, engine=None):
        self.credentials = credentials  # callable: credential_ref -> V3Credential | Community
        self.allow_v2c = allow_v2c
        self.engine = engine or SnmpEngine()
        self.diagnostics = []
        self._lock = asyncio.Lock()

    def close(self):
        self.engine.close_dispatcher()

    async def read(self, configuration):
        parsed = parse_configuration(configuration, allow_v2c=self.allow_v2c)
        security = _security(parsed["version"], self.credentials(parsed["credential_ref"]))
        target = await UdpTransportTarget.create(
            (parsed["host"], parsed["port"]), timeout=parsed["timeout"], retries=parsed["retries"]
        )
        observations, diagnostics = [], []
        async with self._lock:
            points = parsed["points"]
            for start in range(0, len(points), MAX_VARBINDS):
                chunk = points[start:start + MAX_VARBINDS]
                bindings = await self._get(security, target, [oid for _, oid in chunk])
                observed_at = datetime.now(UTC).isoformat()
                for (point_id, oid), (returned, value) in zip(chunk, bindings, strict=True):
                    if str(returned) != oid:
                        raise SnmpProtocolError("Response bindings do not match the request.")
                    if isinstance(value, MISSING):
                        diagnostics.append({"point_id": point_id, "kind": "NOT_AVAILABLE"})
                        continue
                    number = convert(value)
                    if number is None:
                        diagnostics.append({"point_id": point_id, "kind": "UNSUPPORTED_TYPE"})
                        continue
                    observations.append(
                        {"point_id": point_id, "observed_at": observed_at, "quality": "GOOD", "value": number}
                    )
        self.diagnostics = diagnostics
        return observations

    async def _get(self, security, target, oids):
        error_indication, error_status, error_index, bindings = await get_cmd(
            self.engine, security, target, ContextData(), *[ObjectType(ObjectIdentity(oid)) for oid in oids]
        )
        if error_indication:
            name = str(error_indication)
            if "timeout" in name.lower() or "No SNMP response" in name:
                raise SnmpTimeout(name)
            if any(marker in name.lower() for marker in AUTH_INDICATIONS):
                raise SnmpAuthenticationError(name)
            raise SnmpProtocolError(name)
        if error_status:
            raise SnmpProtocolError(f"{error_status.prettyPrint()} at index {int(error_index)}")
        if len(bindings) != len(oids):
            raise SnmpProtocolError("Response binding count does not match the request.")
        return [(binding[0], binding[1]) for binding in bindings]


# Notification receiver -----------------------------------------------------------------


class ReceiverFeed:
    """Supervisor adapter draining a started ``TrapReceiver`` for SNMP_TRAP assignments.

    One receiver serves every event assignment on its port. Events are partitioned by
    sender address so that each assignment only drains its own source; each partition is
    bounded and overflow is counted, never silently merged into another assignment.
    """

    def __init__(self, receiver, *, max_events=100, max_held=1000):
        self.receiver, self.max_events, self.max_held = receiver, max_events, max_held
        self.held = {}
        self.dropped = 0

    def _partition(self):
        while True:
            try:
                event = self.receiver.queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            host = event["source"].rpartition(":")[0].strip("[]")
            held = self.held.setdefault(host, [])
            if len(held) >= self.max_held:
                self.dropped += 1
            else:
                held.append(event)

    async def read(self, configuration):
        self._partition()
        held = self.held.get(configuration["host"], [])
        events, self.held[configuration["host"]] = held[: self.max_events], held[self.max_events:]
        return events



class TrapReceiver:
    """Independent SNMP notification (trap/inform) receiver.

    Accepts SNMPv3 notifications from configured users (authenticated, optionally
    private) and, only if explicitly enabled, SNMPv2c communities. Each accepted
    notification becomes a bounded, normalized event placed on a bounded queue; when
    the queue is full the event is counted as dropped rather than blocking the
    dispatcher. Unauthenticated or unknown-user messages never reach the queue.
    This qualifies the receiver only: backend normalized-event ingestion is separate.
    """

    def __init__(self, *, host="127.0.0.1", port=0, v3_users=(), communities=(), max_queue=1000, max_bindings=64):
        self.engine = snmp_engine.SnmpEngine()
        self.queue = asyncio.Queue(maxsize=max_queue)
        self.dropped = 0
        self.max_bindings = max_bindings
        self._address = (host, port)
        # Informs are authenticated against this receiver's engine. Traps are authenticated
        # against the sender's engine, so a trap user is registered with that engine ID.
        for user, sender_engine_id in v3_users:
            if not isinstance(user, V3Credential):
                raise SnmpConfigurationError("Receiver users must be SNMPv3 credentials.")
            snmp_config.add_v3_user(
                self.engine,
                user.user,
                AUTH[user.auth_protocol],
                user.auth_key,
                PRIVACY[user.priv_protocol] if user.priv_protocol else snmp_config.USM_PRIV_NONE,
                user.priv_key,
                **({"securityEngineId": sender_engine_id} if sender_engine_id else {}),
            )
        for index, community in enumerate(communities):
            snmp_config.add_v1_system(self.engine, f"collector-area-{index}", community.community)

    async def start(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(self._address)
        sock.setblocking(False)
        self.address = sock.getsockname()[:2]
        transport = udp.UdpAsyncioTransport().open_server_mode(sock=sock)
        snmp_config.add_transport(self.engine, udp.DOMAIN_NAME, transport)
        ntfrcv.NotificationReceiver(self.engine, self._received)
        await transport._lport  # the datagram endpoint is open once this resolves
        return self.address

    def close(self):
        self.engine.close_dispatcher()

    def _received(self, engine, state_reference, context_engine_id, context_name, bindings, cb_ctx):
        execution = engine.observer.get_execution_context("rfc3412.receiveMessage:request")
        source = execution["transportAddress"]
        event = {
            "received_at": datetime.now(UTC).isoformat(),
            "source": f"{source[0]}:{source[1]}",
            "security_model": int(execution["securityModel"]),
            "security_name": str(execution["securityName"]),
            "bindings": [
                {"oid": str(oid), "value": value.prettyPrint()[:256]}
                for oid, value in list(bindings)[: self.max_bindings]
            ],
            "truncated": len(bindings) > self.max_bindings,
        }
        try:
            self.queue.put_nowait(event)
        except asyncio.QueueFull:
            self.dropped += 1
