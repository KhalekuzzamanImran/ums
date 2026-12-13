"""The Track E vendor host: real TLS, the real online queue and a verifiable signed response."""

import base64
import datetime as dt
import ipaddress
import json
import os
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from uuid import uuid4

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.x509.oid import NameOID
from django.test import SimpleTestCase


def _pki(directory):
    now = dt.datetime.now(dt.UTC)
    ca_key, leaf_key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic test CA")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(minutes=5))
          .not_valid_after(now + dt.timedelta(days=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))
    leaf = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]))
            .issuer_name(ca_name).public_key(leaf_key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                           critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .add_extension(x509.ExtendedKeyUsage([x509.OID_SERVER_AUTH]), critical=False)
            .sign(ca_key, hashes.SHA256()))
    paths = {name: Path(directory) / f"{name}.pem" for name in ("ca", "leaf", "key")}
    paths["ca"].write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    paths["leaf"].write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    paths["key"].write_bytes(leaf_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                    serialization.NoEncryption()))
    return paths


class QualificationHostTest(SimpleTestCase):
    def test_online_queue_round_trip_over_tls(self):
        installation, tenant = str(uuid4()), str(uuid4())
        with tempfile.TemporaryDirectory() as directory:
            pki = _pki(directory)
            token_file = Path(directory) / "installation.token"
            environment = {key: value for key, value in os.environ.items() if key != "DJANGO_SETTINGS_MODULE"}
            environment["VENDOR_TEST_DATABASE"] = "memory"
            process = subprocess.Popen(
                [sys.executable, "-m", "licensing.qualification_server", "--installation", installation,
                 "--tenant", tenant, "--cert", str(pki["leaf"]), "--key", str(pki["key"]),
                 "--credential-out", str(token_file), "--seconds", "120", "--publish-test-trust",
                 "--features", "bms.edge", "--device-capacity", "10"],
                cwd=Path(__file__).resolve().parents[1], env=environment,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            try:
                ready = json.loads(process.stdout.readline())
                self.assertEqual(ready["event"], "ready", process.stderr.read() if not ready else "")
                base = f"https://127.0.0.1:{ready['port']}/api/v1/installation/activation-requests/"
                context = ssl.create_default_context(cafile=str(pki["ca"]))
                token = token_file.read_text(encoding="utf-8")

                def call(url, body=None, credential=token):
                    request = urllib.request.Request(
                        url, data=json.dumps(body).encode() if body is not None else None,
                        headers={"Authorization": f"Installation {credential}",
                                 "Content-Type": "application/json"})
                    try:
                        with urllib.request.urlopen(request, context=context, timeout=10) as response:
                            return response.status, json.loads(response.read())
                    except urllib.error.HTTPError as exc:
                        return exc.code, None

                activation = json.dumps({"version": 1, "operation": "activate", "installation_id": installation,
                                         "tenant_id": tenant, "last_sequence": None})
                request_id = str(uuid4())
                self.assertEqual(call(base, {"activation_request": activation, "request_id": request_id},
                                      credential="x" * 43)[0], 401)
                status, queued = call(base, {"activation_request": activation, "request_id": request_id})
                self.assertEqual((status, queued["status"]), (202, "PENDING"))
                reviewed = json.loads(process.stdout.readline())
                self.assertEqual((reviewed["event"], reviewed["status"]), ("reviewed", 200))
                status, issued = call(f"{base}{request_id}/")
                self.assertEqual((status, issued["status"], issued["sequence"]), (200, "ISSUED", 1))
                envelope = issued["response"]
                payload = base64.b64decode(envelope["payload"])
                Ed25519PublicKey.from_public_bytes(base64.b64decode(ready["public_key"])).verify(
                    base64.b64decode(envelope["signature"]), payload)
                document = json.loads(payload)
                self.assertEqual((document["installation_id"], document["tenant_id"]), (installation, tenant))
                self.assertEqual(document["key_id"], ready["key_id"])
                self.assertEqual(call(f"{base}trust/", credential="x" * 43)[0], 401)
                status, trust = call(f"{base}trust/")
                self.assertEqual(status, 200)
                trust_payload = base64.b64decode(trust["payload"])
                trust_doc = json.loads(trust_payload)
                trust_public = ready["trust_roots"][trust_doc["root_key_id"]]
                Ed25519PublicKey.from_public_bytes(base64.b64decode(trust_public)).verify(
                    base64.b64decode(trust["signature"]), trust_payload)
                self.assertEqual((trust_doc["installation_id"], trust_doc["tenant_id"]), (installation, tenant))
                self.assertEqual(trust_doc["keys"][ready["key_id"]]["public_key"], ready["public_key"])
                # Without the synthetic CA the client refuses the server certificate.
                with self.assertRaises(urllib.error.URLError):
                    urllib.request.urlopen(f"{base}{request_id}/", context=ssl.create_default_context(),
                                           timeout=10)
                if os.environ.get("UMS_QUALIFY_CROSS_REPOSITORY") == "1":
                    self._verify_backend_sync({
                        "installation": installation, "tenant": tenant, "response": envelope,
                        "public_key": ready["public_key"], "key_id": ready["key_id"],
                        "trust_roots": ready["trust_roots"], "trust_endpoint": base,
                        "ca_file": str(pki["ca"]), "credential_file": str(token_file),
                    })
            finally:
                process.terminate()
                process.communicate(timeout=15)
            self.assertNotIn("PRIVATE KEY", ready.get("public_key", ""))

    def _verify_backend_sync(self, fixture):
        test_script = Path(__file__).with_name("backend_qualification.py").resolve()
        backend = test_script.parents[2] / "common-ums"
        environment = {**os.environ, "PYTHONPATH": str(backend / "backend")}
        environment.pop("VIRTUAL_ENV", None)
        interpreter = os.environ.get("UMS_BACKEND_QUALIFICATION_PYTHON")
        command = [interpreter] if interpreter else ["uv", "run", "--locked", "python"]
        result = subprocess.run(
            [*command, str(test_script)], cwd=backend, env=environment, input=json.dumps(fixture),
            capture_output=True, text=True, timeout=90, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("synchronized authenticated signed trust over verified HTTPS", result.stdout)
