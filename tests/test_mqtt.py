"""MQTT adapter tests.

Decoding and configuration tests always run. Broker tests run against a disposable
Eclipse Mosquitto 2.0 container on loopback with a synthetic CA, TLS, password
authentication and a topic ACL; they are skipped when Docker is unavailable.
"""

import asyncio
import json
import shutil
import socket
import ssl
import subprocess
import tempfile
import time
import unittest
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Address
from pathlib import Path
from uuid import uuid4

import paho.mqtt.client as mqtt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from ums_edge.mqtt import MqttConfigurationError, MqttSubscriber, decode, parse_configuration

IMAGE = "eclipse-mosquitto:2.0"


def _point(topic, **extra):
    return {"id": str(uuid4()), "topic": topic, **extra}


def configuration(port, points, **overrides):
    return {
        "protocol": "MQTT", "read_only": True, "host": "localhost", "port": port, "tls": True,
        "client_id": "edge-test", "credential_ref": "broker", "qos": 1, "points": points,
    } | overrides


class DecodeTest(unittest.TestCase):
    def test_payload_rules(self):
        now = datetime.now(UTC)
        self.assertEqual(decode(b"12.5", "value", now, require_timestamp=False), (now, 12.5))
        stamp = (now - timedelta(minutes=1)).isoformat()
        observed, value = decode(json.dumps({"kw": 3, "ts": stamp}).encode(), "kw", now, require_timestamp=True)
        self.assertEqual((observed.isoformat(), value), (stamp, 3))
        for payload, kwargs in (
            (b"NaN", {}), (b"true", {}), (b'"7"', {}), (b'{"value": null}', {}), (b"x" * 5000, {}),
            (b'{"value": 1, "ts": "2026-01-01T00:00:00"}', {}), (b"\xff", {}),
            (json.dumps({"value": 1, "ts": (now + timedelta(hours=1)).isoformat()}).encode(), {}),
            (b"5", {"require_timestamp": True}),
        ):
            with self.assertRaises((ValueError, UnicodeDecodeError), msg=payload[:40]):
                decode(payload, "value", now, **({"require_timestamp": False} | kwargs))

    def test_configuration_requires_tls_exact_topics_and_read_only(self):
        good = configuration(8883, [_point("plant/a")])
        self.assertEqual(parse_configuration(good)["qos"], 1)
        for bad in ({"tls": False}, {"read_only": False}, {"qos": 2}, {"retained": "always"},
                    {"client_id": "bad id"}, {"points": [_point("plant/#")]}, {"points": [_point("plant/+/x")]},
                    {"points": [_point("a"), _point("a")]}, {"points": [_point("a", field="1x")]}):
            with self.assertRaises(MqttConfigurationError, msg=bad):
                parse_configuration(good | bad)


def _docker_available():
    if shutil.which("docker") is None:
        return False
    found = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, check=False)
    return found.returncode == 0


def _certificates(directory):
    def key():
        return ec.generate_private_key(ec.SECP256R1())

    now = datetime.now(UTC)
    ca_key, server_key = key(), key()
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic test CA")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
          .not_valid_after(now + timedelta(days=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))
    server = (x509.CertificateBuilder()
              .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]))
              .issuer_name(ca_name).public_key(server_key.public_key())
              .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
              .not_valid_after(now + timedelta(days=1))
              .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"),
                                                          x509.IPAddress(IPv4Address("127.0.0.1"))]), critical=False)
              .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
              .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
              .sign(ca_key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    (directory / "ca.crt").write_bytes(ca.public_bytes(pem))
    (directory / "server.crt").write_bytes(server.public_bytes(pem))
    (directory / "server.key").write_bytes(server_key.private_bytes(
        pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def _free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@unittest.skipUnless(_docker_available(), "Requires Docker and the eclipse-mosquitto:2.0 image.")
class BrokerTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = Path(tempfile.mkdtemp(prefix="ums-edge-mqtt-"))
        _certificates(cls.directory)
        cls.passwords = {"collector": "synthetic-collector-pass", "publisher": "synthetic-publisher-pass"}
        (cls.directory / "acl").write_text(
            "user collector\ntopic read plant/#\n\nuser publisher\ntopic write plant/#\ntopic write other/#\n"
        )
        (cls.directory / "mosquitto.conf").write_text(
            "listener 8883\ncafile /mosquitto/config/ca.crt\ncertfile /mosquitto/config/server.crt\n"
            "keyfile /mosquitto/config/server.key\ntls_version tlsv1.2\nallow_anonymous false\n"
            "password_file /mosquitto/config/passwd\nacl_file /mosquitto/config/acl\n"
        )
        cls.port = _free_port()
        cls.name = f"ums-edge-mqtt-test-{uuid4().hex[:8]}"
        mount = f"{cls.directory}:/mosquitto/config"
        (cls.directory / "passwd").write_text("")
        for user, password in cls.passwords.items():
            subprocess.run(["docker", "run", "--rm", "-v", mount, IMAGE, "mosquitto_passwd", "-b",
                            "/mosquitto/config/passwd", user, password], check=True, capture_output=True)
        subprocess.run(["docker", "run", "-d", "--name", cls.name, "--label", "purpose=ums-edge-collector-test",
                        "-p", f"127.0.0.1:{cls.port}:8883", "-v", mount, IMAGE], check=True, capture_output=True)
        cls._wait_ready()

    @classmethod
    def _wait_ready(cls):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", cls.port), timeout=1):
                    return
            except OSError:
                time.sleep(0.25)
        raise RuntimeError("Synthetic broker did not start.")

    @classmethod
    def tearDownClass(cls):
        subprocess.run(["docker", "rm", "-f", cls.name], capture_output=True, check=False)
        shutil.rmtree(cls.directory, ignore_errors=True)

    def publisher(self):
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"pub-{uuid4().hex[:6]}")
        client.tls_set_context(ssl.create_default_context(cafile=str(self.directory / "ca.crt")))
        client.username_pw_set("publisher", self.passwords["publisher"])
        client.connect("localhost", self.port)
        client.loop_start()
        self.addCleanup(client.loop_stop)
        self.addCleanup(client.disconnect)
        return client

    def subscriber(self, password=None, ca=None):
        subscriber = MqttSubscriber(
            lambda reference: ("collector", password or self.passwords["collector"]),
            ca_file=str(ca or self.directory / "ca.crt"),
        )
        self.addCleanup(subscriber.close)
        return subscriber

    async def wait_for(self, predicate, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            await asyncio.sleep(0.05)
        return False

    async def collect(self, subscriber, config, count, timeout=10):
        rows = []
        deadline = time.monotonic() + timeout
        while len(rows) < count and time.monotonic() < deadline:
            rows += await subscriber.read(config)
            await asyncio.sleep(0.05)
        return rows

    async def test_subscribes_over_verified_tls_and_handles_duplicates_retained_and_invalid_payloads(self):
        topic = f"plant/{uuid4().hex[:6]}"
        energy, power = _point(f"{topic}/energy"), _point(f"{topic}/power", field="kw")
        publisher = self.publisher()
        stamp = (datetime.now(UTC) - timedelta(minutes=2)).isoformat()
        publisher.publish(f"{topic}/energy", "41", qos=1, retain=True).wait_for_publish(5)
        subscriber = self.subscriber()
        config = configuration(self.port, [energy, power])
        await subscriber.read(config)
        self.assertTrue(await self.wait_for(subscriber.connected.is_set))
        await asyncio.sleep(0.3)  # subscription acknowledgement
        for payload in ("42", json.dumps({"kw": 7.5, "ts": stamp}), json.dumps({"kw": 7.5, "ts": stamp}), "not-json"):
            target = f"{topic}/energy" if payload in ("42", "not-json") else f"{topic}/power"
            publisher.publish(target, payload, qos=1).wait_for_publish(5)
        publisher.publish(f"other/{topic}", "1", qos=1).wait_for_publish(5)
        rows = await self.collect(subscriber, config, 2)
        await asyncio.sleep(0.3)
        rows += await subscriber.read(config)
        values = sorted((row["point_id"], row["value"]) for row in rows)
        self.assertEqual(values, sorted([(energy["id"], 42), (power["id"], 7.5)]))
        self.assertEqual(next(r for r in rows if r["point_id"] == power["id"])["observed_at"], stamp)
        counters = subscriber.counters
        self.assertEqual((counters["retained_dropped"], counters["duplicates"], counters["invalid"]), (1, 1, 1))
        self.assertEqual(counters["unknown_topic"], 0)  # unconfigured topics are never subscribed

        # Accepting retained messages still requires the payload's own observation time.
        accepting = MqttSubscriber(lambda ref: ("collector", self.passwords["collector"]),
                                   ca_file=str(self.directory / "ca.crt"))
        self.addCleanup(accepting.close)
        publisher.publish(f"{topic}/power", json.dumps({"kw": 9, "ts": stamp}), qos=1, retain=True).wait_for_publish(5)
        retained = configuration(self.port, [energy, power], retained="accept", client_id="edge-retained")
        rows = await self.collect(accepting, retained, 1)
        self.assertEqual([(r["point_id"], r["value"]) for r in rows], [(power["id"], 9)])
        self.assertTrue(await self.wait_for(lambda: accepting.counters["invalid"] == 1))  # "41" has no time

    async def test_rejects_bad_credentials_and_untrusted_certificates(self):
        config = configuration(self.port, [_point("plant/denied")], client_id="edge-denied")
        wrong = self.subscriber(password="not-the-password")
        await wrong.read(config)
        self.assertFalse(await self.wait_for(wrong.connected.is_set, timeout=3))
        other_ca = Path(tempfile.mkdtemp(prefix="ums-edge-other-ca-"))
        self.addCleanup(shutil.rmtree, other_ca, True)
        _certificates(other_ca)
        untrusted = self.subscriber(ca=other_ca / "ca.crt")
        await untrusted.read(config | {"client_id": "edge-untrusted"})
        self.assertFalse(await self.wait_for(untrusted.connected.is_set, timeout=3))
        self.assertEqual(wrong.counters["connects"] + untrusted.counters["connects"], 0)

    async def test_reconnects_and_restores_subscriptions_after_broker_restart(self):
        point = _point(f"plant/{uuid4().hex[:6]}")
        subscriber = self.subscriber()
        config = configuration(self.port, [point], client_id="edge-restart")
        await subscriber.read(config)
        self.assertTrue(await self.wait_for(subscriber.connected.is_set))
        subprocess.run(["docker", "restart", "-t", "1", self.name], check=True, capture_output=True)
        self._wait_ready()
        self.assertTrue(await self.wait_for(lambda: subscriber.counters["connects"] >= 2, timeout=90))
        await asyncio.sleep(0.5)
        self.publisher().publish(point["topic"], "5", qos=1).wait_for_publish(5)
        rows = await self.collect(subscriber, config, 1)
        self.assertEqual([r["value"] for r in rows], [5])


if __name__ == "__main__":
    unittest.main()
