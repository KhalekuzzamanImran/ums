import base64
import json
import os
import secrets
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
)
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection, connections
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from .api import token_digest
from .models import (
    ActivationRecord,
    ApiCredential,
    AuditEvent,
    Customer,
    EntitlementPlan,
    Installation,
    Issuance,
)

URL = "/api/v1/activations/"


def _signing_environment(test):
    """Point the process at a disposable Ed25519 key for the duration of a test."""
    key = Ed25519PrivateKey.generate()
    handle = tempfile.NamedTemporaryFile(delete=False, suffix=".pem")
    handle.write(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    handle.close()
    previous = {name: os.environ.get(name) for name in ("VENDOR_SIGNING_KEY_FILE", "VENDOR_SIGNING_KEY_ID")}
    os.environ.update(VENDOR_SIGNING_KEY_FILE=handle.name, VENDOR_SIGNING_KEY_ID="test-key")

    def restore():
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        os.unlink(handle.name)

    test.addCleanup(restore)
    return key


class Fixture:
    def setup(self):
        self.key = _signing_environment(self)
        self.customer = Customer.objects.create(name="Synthetic customer")
        self.installation = Installation.objects.create(
            customer=self.customer, installation_id=uuid4(), tenant_id=uuid4()
        )
        self.plan = EntitlementPlan.objects.create(
            name="BMS", modules=["bms"], features=["bms.edge"], device_capacity=10, collector_capacity=2
        )
        self.signer = get_user_model().objects.create_user(username="signer")
        self.signer.user_permissions.add(Permission.objects.get(codename="sign_license"))
        self.reader = get_user_model().objects.create_user(username="reader")
        self.token = self.credential(self.signer)
        self.reader_token = self.credential(self.reader)

    def credential(self, user):
        token = secrets.token_urlsafe(48)
        ApiCredential.objects.create(operator=user, name=user.username, digest=token_digest(token))
        return token

    def activation(self, operation="activate", last_sequence=None, installation=None):
        installation = installation or self.installation
        return json.dumps(
            {
                "version": 1,
                "operation": operation,
                "installation_id": str(installation.installation_id),
                "tenant_id": str(installation.tenant_id),
                "last_sequence": last_sequence,
            }
        )

    def post(self, token, request_id=None, raw=None, client=None, **extra):
        body = {
            "activation_request": raw if raw is not None else self.activation(),
            "request_id": str(request_id or uuid4()),
            "plan": self.plan.pk,
            "expires_at": int(timezone.now().timestamp()) + 3600,
            **extra,
        }
        headers = {"HTTP_AUTHORIZATION": f"Vendor {token}"} if token else {}
        return (client or Client()).post(
            URL, json.dumps(body), content_type="application/json", secure=True, **headers
        )


class ActivationApiTest(Fixture, TestCase):
    def setUp(self):
        self.setup()

    def test_authentication_is_required(self):
        self.assertEqual(self.post(None).status_code, 401)
        self.assertEqual(self.post("x" * 40).status_code, 401)
        ApiCredential.objects.filter(operator=self.signer).update(active=False)
        self.assertEqual(self.post(self.token).status_code, 401)
        self.assertFalse(Issuance.objects.exists())

    def test_operator_without_signing_permission_is_denied_and_audited(self):
        result = self.post(self.reader_token)
        self.assertEqual(result.status_code, 403)
        self.assertFalse(Issuance.objects.exists())
        self.assertTrue(AuditEvent.objects.filter(action="activation.denied", actor=self.reader).exists())
        self.assertEqual(ActivationRecord.objects.get().outcome, "DENIED")

    def test_issues_verifiable_license_and_retry_is_idempotent(self):
        request_id = uuid4()
        first = self.post(self.token, request_id)
        self.assertEqual(first.status_code, 200, first.content)
        document = first.json()["response"]
        payload = base64.b64decode(document["payload"])
        self.key.public_key().verify(base64.b64decode(document["signature"]), payload)
        data = json.loads(payload)
        self.assertEqual(data["tenant_id"], str(self.installation.tenant_id))
        self.assertEqual((data["sequence"], data["features"]), (1, ["bms.edge"]))
        # A transport retry with the same request_id returns the same signed document.
        again = self.post(self.token, request_id, expires_at=data["expires_at"])
        self.assertEqual(again.json(), first.json())
        self.assertEqual(Issuance.objects.count(), 1)
        # Replaying the consumed activation under a new request_id is refused.
        self.assertEqual(self.post(self.token).status_code, 409)
        renewal = self.post(self.token, raw=self.activation("renew", 1))
        self.assertEqual(renewal.json()["sequence"], 2)
        self.assertEqual(AuditEvent.objects.filter(action="license.issued").count(), 2)
        self.assertEqual(AuditEvent.objects.filter(action="license.replayed").count(), 1)
        outcomes = list(ActivationRecord.objects.order_by("pk").values_list("outcome", flat=True))
        self.assertEqual(outcomes, ["ISSUED", "REPLAYED", "CONFLICT", "ISSUED"])

    def test_tampered_or_foreign_bindings_are_rejected(self):
        foreign = Installation.objects.create(
            customer=self.customer, installation_id=uuid4(), tenant_id=uuid4(), active=False
        )
        self.assertEqual(self.post(self.token, raw=self.activation(installation=foreign)).status_code, 403)
        unknown = json.loads(self.activation())
        unknown["tenant_id"] = str(uuid4())
        self.assertEqual(self.post(self.token, raw=json.dumps(unknown)).status_code, 404)
        duplicate = self.activation()[:-1] + ', "version": 1}'
        self.assertEqual(self.post(self.token, raw=duplicate).status_code, 400)
        self.assertFalse(Issuance.objects.exists())

    def test_transport_limits(self):
        self.assertEqual(self.post(self.token, raw="x" * 20000).status_code, 413)
        insecure = Client().post(
            URL, "{}", content_type="application/json", HTTP_AUTHORIZATION=f"Vendor {self.token}"
        )
        self.assertEqual(insecure.status_code, 403)
        self.assertEqual(Client().get(URL, secure=True).status_code, 405)

    def test_signer_outage_is_retryable(self):
        os.environ["VENDOR_SIGNING_KEY_FILE"] = os.path.join(tempfile.gettempdir(), str(uuid4()))
        self.assertEqual(self.post(self.token).status_code, 503)
        self.assertFalse(Issuance.objects.exists())


@unittest.skipUnless(
    os.environ.get("VENDOR_TEST_DATABASE") == "postgres", "Requires the disposable PostgreSQL database."
)
class ConcurrentIssuanceTest(Fixture, TransactionTestCase):
    def setUp(self):
        self.setup()

    def test_concurrent_activations_issue_exactly_one_license(self):
        self.assertEqual(connection.vendor, "postgresql")
        ready = Barrier(4)

        def submit(_):
            try:
                ready.wait(timeout=10)
                return self.post(self.token).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = sorted(pool.map(submit, range(4)))
        self.assertEqual(statuses, [200, 409, 409, 409])
        self.assertEqual(Issuance.objects.filter(installation=self.installation).count(), 1)


@override_settings(VENDOR_ALLOW_INSECURE_API=False)
class CredentialCommandTest(TestCase):
    def test_token_is_printed_once_and_only_its_digest_is_stored(self):
        from io import StringIO

        from django.core.management import call_command

        get_user_model().objects.create_user(username="ops")
        out = StringIO()
        call_command("create_api_credential", operator="ops", name="automation", stdout=out)
        token = out.getvalue().strip()
        stored = ApiCredential.objects.get()
        self.assertEqual(stored.digest, token_digest(token))
        self.assertNotIn(token, json.dumps(list(ApiCredential.objects.values()), default=str))
