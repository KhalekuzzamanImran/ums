"""Disposable production-mode console host for the LIC-A05 browser qualification.

Never run against a vendor database that holds real customers or signing material.

  VENDOR_CONSOLE_STATE   directory outside the repository: generated secrets (env.json) and the pin
  VENDOR_CONSOLE_TLS     directory holding a disposable loopback tls.pem and tls-key.pem
  POSTGRES_DB, POSTGRES_USER, POSTGRES_HOST, POSTGRES_PORT
                         an empty disposable PostgreSQL database

prepare  migrate; create three synthetic operators (signer with every console grant, operator
         without signing grants, customers-only viewer); generate a disposable signing key and a
         separate disposable trust root in the state directory; register the edge protocol
         catalog and the signing key; create two fresh installations whose first trust snapshot
         activates that key; write fixture.json and the leaf SPKI pin for playwright.config.ts.
serve    the real vendor.settings (DEBUG off, Secure cookies) over TLS on 127.0.0.1:18444.
"""
import base64
import hashlib
import json
import os
import secrets
import ssl
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATE = Path(os.environ["VENDOR_CONSOLE_STATE"])
TLS = Path(os.environ["VENDOR_CONSOLE_TLS"])
PORT = 18444
SIGNING_KEY_ID = "qual-signing-1"


def _disposable_key(path):
    """Generate a disposable Ed25519 key once; it never leaves the state directory."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

    if not path.exists():
        key = Ed25519PrivateKey.generate()
        path.write_bytes(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))


def _setup():
    STATE.mkdir(parents=True, exist_ok=True)
    store = STATE / "env.json"
    if not store.exists():
        store.write_text(json.dumps({"secret": secrets.token_urlsafe(48), "password": secrets.token_urlsafe(18)}))
    values = json.loads(store.read_text())
    os.environ.update({
        "VENDOR_DJANGO_SECRET_KEY": values["secret"],
        "DJANGO_SETTINGS_MODULE": "vendor.settings",
        "VENDOR_SIGNING_KEY_FILE": str(STATE / "signing.pem"),
        "VENDOR_SIGNING_KEY_ID": SIGNING_KEY_ID,
        "VENDOR_TRUST_ROOT_KEY_FILE": str(STATE / "trust-root.pem"),
        "VENDOR_TRUST_ROOT_KEY_ID": "qual-trust-root",
    })
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    import django

    django.setup()
    return values["password"]


def prepare():
    password = _setup()
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from django.contrib.auth.models import Permission, User
    from django.core.management import call_command

    from uuid import uuid4

    from licensing.models import Customer, Installation, ProductFeature, ProductModule, SigningKey
    from licensing.signing import configured_signer
    from licensing.trust import publish_trust
    from licensing.workflows import public_key_metadata, register_signing_key

    for name in ("signing.pem", "trust-root.pem"):
        _disposable_key(STATE / name)
    call_command("migrate", verbosity=0, interactive=False)
    licensing = Permission.objects.filter(content_type__app_label="licensing")
    grants = {
        "console-signer": licensing,
        "console-operator": licensing.exclude(codename__in=["sign_license", "add_signingkey"]),
        "console-viewer": licensing.filter(codename="view_customer"),
    }
    for name, permissions in grants.items():
        user, _ = User.objects.get_or_create(username=name)
        user.set_password(password)
        user.is_staff = False
        user.save()
        user.user_permissions.set(permissions)
    signer = User.objects.get(username="console-signer")
    call_command("register_edge_protocols", actor="console-signer", verbosity=0)
    bms, _ = ProductModule.objects.get_or_create(code="bms", defaults={"label": "BMS"})
    ProductFeature.objects.get_or_create(code="bms.edge", defaults={"label": "Edge collection", "module": bms})
    key_id, key = configured_signer()
    public, _ = public_key_metadata(key.public_key())
    if not SigningKey.objects.filter(key_id=key_id).exists():
        register_signing_key(actor=signer, key_id=key_id, public_key=public, notes="Disposable qualification key")
    # Fresh installations every run, so earlier sequences never collide with this run.
    customer, _ = Customer.objects.get_or_create(name="Synthetic qualification customer")
    run = uuid4().hex[:8]
    installations = {}
    for role in ("offline", "online"):
        record = Installation.objects.create(
            customer=customer, installation_id=uuid4(), tenant_id=uuid4(), label=f"Plant {role} {run}"
        )
        publish_trust(actor=signer, installation_pk=record.pk, activate_keys=[key_id])
        installations[role] = {
            "pk": record.pk, "label": record.label,
            "installation_id": str(record.installation_id), "tenant_id": str(record.tenant_id),
        }
    (STATE / "fixture.json").write_text(json.dumps({
        "customer": customer.name, "installations": installations, "signing_key_id": key_id,
        "signing_public_key": public,
    }))
    leaf = x509.load_pem_x509_certificate((TLS / "tls.pem").read_bytes())
    spki = leaf.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    (STATE / "spki.txt").write_text(base64.b64encode(hashlib.sha256(spki).digest()).decode())
    print("prepared", {name: rows.count() for name, rows in grants.items()})


def serve():
    _setup()
    from django.core.handlers.wsgi import WSGIHandler
    from django.core.servers.basehttp import ThreadedWSGIServer, WSGIRequestHandler

    class Handler(WSGIRequestHandler):
        def get_environ(self):
            environ = super().get_environ()
            environ["HTTPS"] = "on"
            return environ

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(TLS / "tls.pem", TLS / "tls-key.pem")
    server = ThreadedWSGIServer(("127.0.0.1", PORT), Handler, allow_reuse_address=False)
    server.daemon_threads = True
    server.set_app(WSGIHandler())
    server.socket = context.wrap_socket(server.socket, server_side=True)
    print(f"serving https://127.0.0.1:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    {"prepare": prepare, "serve": serve}[sys.argv[1]]()
