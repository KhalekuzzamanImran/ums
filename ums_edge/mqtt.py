"""Read-only MQTT subscription adapter.

The collector only subscribes; it never publishes. Connections require TLS with
certificate and host-name verification and broker authentication; the password is
resolved from the local secret store through ``credential_ref``. Subscriptions are the
exact configured topics (no wildcards), so the collector reads only what it was
assigned. Built on Eclipse paho-mqtt 2.x.

Semantics:
- QoS 0 or 1 per configuration. QoS 1 redeliveries and repeated payloads are
  de-duplicated by observation identity (point, observation time, value).
- Retained messages: ``"retained": "ignore"`` (default) drops them. ``"accept"``
  takes them only when the payload carries its own observation time, because a
  retained message's receive time says nothing about when it was measured.
- Payloads are bounded (4 KiB) and must be a number or a JSON object with a numeric
  ``value`` (or the configured field) and optional aware ISO-8601 ``ts``.
- The receive queue is bounded; overflow drops the newest message and counts it.
- Reconnection uses paho's bounded exponential backoff; subscriptions are restored
  on every connection.
"""

import json
import math
import queue
import re
import ssl
import threading
from collections import OrderedDict
from datetime import UTC, datetime, timedelta
from uuid import UUID

import paho.mqtt.client as mqtt

MAX_PAYLOAD = 4096
MAX_POINTS = 500
TOPIC = re.compile(r"^[^#+\x00]{1,256}$")
FIELD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


class MqttConfigurationError(ValueError):
    pass


def parse_configuration(configuration):
    if configuration.get("protocol") != "MQTT" or configuration.get("read_only") is not True:
        raise MqttConfigurationError("MQTT requires explicit read-only configuration.")
    host, port = configuration.get("host"), configuration.get("port", 8883)
    qos, keepalive = configuration.get("qos", 1), configuration.get("keepalive_seconds", 60)
    retained = configuration.get("retained", "ignore")
    client_id = configuration.get("client_id")
    reference = configuration.get("credential_ref")
    if (not isinstance(host, str) or not 1 <= len(host) <= 253
            or type(port) is not int or not 1 <= port <= 65535
            or qos not in (0, 1) or type(keepalive) is not int or not 10 <= keepalive <= 600
            or retained not in ("ignore", "accept")
            or not isinstance(client_id, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", client_id)
            or not isinstance(reference, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", reference)):
        raise MqttConfigurationError("Invalid MQTT endpoint configuration.")
    if configuration.get("tls") is not True:
        raise MqttConfigurationError("MQTT requires TLS.")
    points = configuration.get("points")
    if not isinstance(points, list) or not 1 <= len(points) <= MAX_POINTS:
        raise MqttConfigurationError("Expected 1 to 500 points.")
    by_topic = {}
    for point in points:
        topic, field = point.get("topic"), point.get("field", "value")
        if not isinstance(topic, str) or not TOPIC.fullmatch(topic) or topic in by_topic:
            raise MqttConfigurationError("Points need distinct exact topics without wildcards.")
        if not isinstance(field, str) or not FIELD.fullmatch(field):
            raise MqttConfigurationError("Invalid payload field.")
        by_topic[topic] = (str(UUID(point["id"])), field)
    return {
        "host": host, "port": port, "qos": qos, "keepalive": keepalive, "retained": retained,
        "client_id": client_id, "credential_ref": reference, "topics": by_topic,
    }


def decode(payload, field, received_at, *, require_timestamp):
    """Return (observed_at, value) or raise ValueError. Never invents a value."""
    if len(payload) > MAX_PAYLOAD:
        raise ValueError("Payload too large.")
    text = payload.decode("utf-8")
    observed = None
    try:
        data = json.loads(text, parse_constant=lambda name: (_ for _ in ()).throw(ValueError(name)))
    except json.JSONDecodeError as exc:
        raise ValueError("Payload is not JSON or a number.") from exc
    if isinstance(data, dict):
        value = data.get(field)
        stamp = data.get("ts")
        if stamp is not None:
            if not isinstance(stamp, str):
                raise ValueError("Invalid timestamp.")
            observed = datetime.fromisoformat(stamp)
            if observed.tzinfo is None:
                raise ValueError("Timestamp must be timezone-aware.")
    else:
        value = data
    if type(value) not in (int, float) or isinstance(value, bool) or not math.isfinite(value):
        raise ValueError("Payload value is not a finite number.")
    if observed is None:
        if require_timestamp:
            raise ValueError("Retained payload has no observation time.")
        observed = received_at
    if observed > received_at + timedelta(minutes=5):
        raise ValueError("Observation time is in the future.")
    return observed.astimezone(UTC), value


class MqttSubscriber:
    """Read-only adapter: ``read`` drains observations received since the last call."""

    def __init__(self, credentials, *, ca_file=None, max_queue=10000, dedup_window=20000):
        self.credentials = credentials  # callable: credential_ref -> (username, password)
        self.ca_file = ca_file
        self.received = queue.Queue(maxsize=max_queue)
        self.counters = {"accepted": 0, "duplicates": 0, "invalid": 0, "retained_dropped": 0,
                         "overflow": 0, "unknown_topic": 0, "subscription_denied": 0, "connects": 0}
        self.connected = threading.Event()
        self._seen = OrderedDict()
        self._window = dedup_window
        self._lock = threading.Lock()
        self._client = None
        self._settings = None

    # paho callbacks run on the network thread ------------------------------------------

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            return
        self.counters["connects"] += 1
        client.subscribe([(topic, self._settings["qos"]) for topic in self._settings["topics"]])
        self.connected.set()

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        self.connected.clear()

    def _on_subscribe(self, client, userdata, mid, reason_codes, properties):
        self.counters["subscription_denied"] += sum(1 for code in reason_codes if code.is_failure)

    def _on_message(self, client, userdata, message):
        settings = self._settings
        target = settings["topics"].get(message.topic)
        if target is None:
            self.counters["unknown_topic"] += 1
            return
        if message.retain and settings["retained"] == "ignore":
            self.counters["retained_dropped"] += 1
            return
        point_id, field = target
        try:
            observed, value = decode(
                message.payload, field, datetime.now(UTC), require_timestamp=bool(message.retain)
            )
        except (ValueError, UnicodeDecodeError, OverflowError):
            self.counters["invalid"] += 1
            return
        identity = (point_id, observed.isoformat(), value)
        with self._lock:
            if identity in self._seen:
                self.counters["duplicates"] += 1
                return
            self._seen[identity] = None
            if len(self._seen) > self._window:
                self._seen.popitem(last=False)
        try:
            self.received.put_nowait(
                {"point_id": point_id, "observed_at": observed.isoformat(), "quality": "GOOD", "value": value}
            )
            self.counters["accepted"] += 1
        except queue.Full:
            self.counters["overflow"] += 1

    # lifecycle ---------------------------------------------------------------------

    def _start(self, settings):
        username, password = self.credentials(settings["credential_ref"])
        client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2, client_id=settings["client_id"], protocol=mqtt.MQTTv311,
            clean_session=True,
        )
        context = ssl.create_default_context(cafile=self.ca_file)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        client.tls_set_context(context)  # verification and host-name checking stay enabled
        client.username_pw_set(username, password)
        client.reconnect_delay_set(min_delay=1, max_delay=60)
        client.max_inflight_messages_set(20)
        client.max_queued_messages_set(1)  # nothing is published; keep the outbound queue minimal
        client.on_connect, client.on_disconnect = self._on_connect, self._on_disconnect
        client.on_subscribe, client.on_message = self._on_subscribe, self._on_message
        self._settings, self._client = settings, client
        client.connect_async(settings["host"], settings["port"], keepalive=settings["keepalive"])
        client.loop_start()

    def close(self):
        if self._client is not None:
            self._client.disconnect()
            self._client.loop_stop()
            self._client = None
            self.connected.clear()

    async def read(self, configuration):
        settings = parse_configuration(configuration)
        if settings != self._settings:
            self.close()
            self._start(settings)
        rows = []
        while len(rows) < 500:
            try:
                rows.append(self.received.get_nowait())
            except queue.Empty:
                break
        return rows
