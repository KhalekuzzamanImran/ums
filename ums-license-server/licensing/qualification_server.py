"""Disposable HTTPS vendor authority for the synthetic four-application scenario (Track E).

Serves the real vendor URL configuration (machine API and online activation queue) over
TLS on loopback, using an in-memory database and a disposable Ed25519 signer generated
in this process. The private key is never written to disk or printed.

The vendor review step is performed by this harness: once a queued request arrives it
is approved through ``workflows.review_online_request`` (the console's own workflow)
with the plan and expiry given on the command line. That is a synthetic operator
decision for qualification, not a licensing policy, and the result says so.

Never use this module for a vendor deployment.

Usage (from this repository)::

    VENDOR_TEST_DATABASE=memory uv run --locked python -m licensing.qualification_server \
        --installation <uuid> --tenant <uuid> --cert leaf.pem --key leaf-key.pem \
        --credential-out installation.token --seconds 300

Progress is written to stdout as JSON lines: ``ready`` (port and public key), then one
``reviewed`` line per approved request, then ``stopped``.
"""

import argparse
import base64
import hashlib
import json
import os
import secrets
import ssl
import sys
import time
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer


def _emit(event, **fields):
    print(json.dumps({"event": event, **fields}, sort_keys=True), flush=True)


class _QuietHandler(WSGIRequestHandler):
    def get_environ(self):
        environ = super().get_environ()
        environ["HTTPS"] = "on"  # wsgiref then reports wsgi.url_scheme = https
        return environ

    def log_message(self, *args):
        pass


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--installation", required=True)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--cert", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--credential-out", required=True)
    parser.add_argument("--modules", default="bms")
    parser.add_argument("--features", default="bms.edge,bms.telemetry")
    parser.add_argument("--device-capacity", type=int, default=5)
    parser.add_argument("--collector-capacity", type=int, default=2)
    parser.add_argument("--license-seconds", type=int, default=3600)
    parser.add_argument("--seconds", type=int, default=300)
    parser.add_argument("--publish-test-trust", action="store_true")
    options = parser.parse_args(argv)

    if os.environ.get("VENDOR_TEST_DATABASE") != "memory":
        raise SystemExit("The qualification server only runs on the in-memory database.")
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "vendor.settings")
    os.environ.setdefault("VENDOR_DJANGO_SECRET_KEY", secrets.token_urlsafe(48))

    import django

    django.setup()
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from django.contrib.auth import get_user_model
    from django.core.handlers.wsgi import WSGIHandler
    from django.core.management import call_command
    from django.utils import timezone

    from .models import Customer, EntitlementPlan, Installation, OnlineActivationRequest, SigningKey
    from .trust import publish_trust
    from .workflows import create_installation_credential, review_online_request

    call_command("migrate", verbosity=0, interactive=False)
    key = Ed25519PrivateKey.generate()
    key_id = "track-e-disposable"

    def signer():
        return key_id, key

    operator = get_user_model().objects.create_superuser(username="track-e-operator", password=None)
    customer = Customer.objects.create(name="Synthetic Track E customer")
    installation = Installation.objects.create(
        customer=customer,
        installation_id=options.installation,
        tenant_id=options.tenant,
        label="Synthetic Track E installation",
    )
    plan = EntitlementPlan.objects.create(
        name="Synthetic Track E plan",
        modules=[code for code in options.modules.split(",") if code],
        features=[code for code in options.features.split(",") if code],
        device_capacity=options.device_capacity,
        collector_capacity=options.collector_capacity,
    )
    token = create_installation_credential(actor=operator, installation=installation)
    public_key = key.public_key().public_bytes_raw()
    trust_root = {}
    if options.publish_test_trust:
        root = Ed25519PrivateKey.generate()
        root_id = "track-e-disposable-root"
        SigningKey.objects.create(
            key_id=key_id,
            public_key=base64.b64encode(public_key).decode(),
            fingerprint=hashlib.sha256(public_key).hexdigest(),
            registered_by=operator,
        )
        publish_trust(
            actor=operator, installation_pk=installation.pk, activate_keys=[key_id],
            signer=lambda: (root_id, root),
        )
        trust_root[root_id] = base64.b64encode(root.public_key().public_bytes_raw()).decode()
    descriptor = os.open(options.credential_out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(token)

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(options.cert, options.key)
    # Single-threaded on purpose: the in-memory database belongs to this thread.
    server = WSGIServer(("127.0.0.1", 0), _QuietHandler)
    server.set_app(WSGIHandler())
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.timeout = 0.5
    _emit(
        "ready",
        port=server.server_address[1],
        key_id=key_id,
        public_key=base64.b64encode(public_key).decode(),
        **({"trust_roots": trust_root} if trust_root else {}),
    )

    deadline = time.monotonic() + options.seconds
    try:
        while time.monotonic() < deadline:
            try:
                server.handle_request()
            except (ssl.SSLError, OSError):
                continue
            for queued in OnlineActivationRequest.objects.filter(
                status=OnlineActivationRequest.PENDING
            ):
                expires_at = int(timezone.now().timestamp()) + options.license_seconds
                outcome = review_online_request(
                    actor=operator,
                    pk=queued.pk,
                    approve=True,
                    plan_pk=plan.pk,
                    expires_at=expires_at,
                    signer=signer,
                )
                _emit(
                    "reviewed",
                    request_id=str(queued.request_id),
                    status=outcome.status,
                    decision="synthetic harness approval",
                )
    finally:
        server.server_close()
        _emit("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
