"""Disposable production-mode console host for the LIC-A05 browser qualification.

Never run against a vendor database that holds real customers or signing material.

  VENDOR_CONSOLE_STATE   directory outside the repository: generated secrets (env.json) and the pin
  VENDOR_CONSOLE_TLS     directory holding a disposable loopback tls.pem and tls-key.pem
  POSTGRES_DB, POSTGRES_USER, POSTGRES_HOST, POSTGRES_PORT
                         an empty disposable PostgreSQL database

prepare  migrate, create two synthetic operators (signing withheld / customers view only) and
         write the leaf SPKI pin that playwright.config.ts gives Chromium.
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


def _setup():
    STATE.mkdir(parents=True, exist_ok=True)
    store = STATE / "env.json"
    if not store.exists():
        store.write_text(json.dumps({"secret": secrets.token_urlsafe(48), "password": secrets.token_urlsafe(18)}))
    values = json.loads(store.read_text())
    os.environ.update({"VENDOR_DJANGO_SECRET_KEY": values["secret"], "DJANGO_SETTINGS_MODULE": "vendor.settings"})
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

    call_command("migrate", verbosity=0, interactive=False)
    licensing = Permission.objects.filter(content_type__app_label="licensing")
    grants = {
        "console-operator": licensing.exclude(codename__in=["sign_license", "add_signingkey"]),
        "console-viewer": licensing.filter(codename="view_customer"),
    }
    for name, permissions in grants.items():
        user, _ = User.objects.get_or_create(username=name)
        user.set_password(password)
        user.is_staff = False
        user.save()
        user.user_permissions.set(permissions)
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
