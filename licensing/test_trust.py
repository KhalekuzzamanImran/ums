import base64
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import connection, connections
from django.test import TransactionTestCase
from django.utils import timezone

from .issuance import issue
from .models import AuditEvent, Customer, EntitlementPlan, Installation, SigningKey
from .trust import envelope, publish_trust
from .workflows import create_installation_credential

TRUST_URL = "/api/v1/installation/activation-requests/trust/"


class TrustPublicationTest(TransactionTestCase):
    def setUp(self):
        self.operator = get_user_model().objects.create_superuser(
            username="root-operator"
        )
        self.root = Ed25519PrivateKey.generate()
        self.issuer = self._register("original")
        self.installation = self._installation()
        self.plan = EntitlementPlan.objects.create(
            name="Plan", device_capacity=1, collector_capacity=1
        )

    def _installation(self):
        return Installation.objects.create(
            customer=Customer.objects.create(name="Synthetic customer"),
            installation_id=uuid4(),
            tenant_id=uuid4(),
        )

    def _register(self, key_id):
        import hashlib

        key = Ed25519PrivateKey.generate()
        public = key.public_key().public_bytes_raw()
        SigningKey.objects.create(
            key_id=key_id,
            public_key=base64.b64encode(public).decode(),
            fingerprint=hashlib.sha256(public).hexdigest(),
            registered_by=self.operator,
        )
        return key

    def _publish(self, **changes):
        return publish_trust(
            actor=self.operator,
            installation_pk=self.installation.pk,
            signer=lambda: ("root", self.root),
            **changes,
        )

    def _issue(self, key_id, key):
        return issue(
            actor=self.operator,
            installation_pk=self.installation.pk,
            plan_pk=self.plan.pk,
            request_id=uuid4(),
            expires_at=int(timezone.now().timestamp()) + 3600,
            key_id=key_id,
            signer=key,
        )

    def _auth(self, installation):
        token = create_installation_credential(
            actor=self.operator, installation=installation
        )
        return f"Installation {token}"

    def test_reviewed_lifecycle_records_are_signed_and_available_to_owner(self):
        self._publish(activate_keys=["original"])
        license_id = self._issue("original", self.issuer).document["license_id"]
        revoked = self._publish(
            license_id=license_id, license_state="REVOKED", reason="Synthetic fixture"
        )
        original = json.loads(bytes(revoked.payload))
        self.root.public_key().verify(bytes(revoked.signature), bytes(revoked.payload))
        self.assertEqual(original["license_status"][license_id]["license_sequence"], 1)
        self.assertEqual(original["license_status"][license_id]["state"], "REVOKED")
        credential = self._auth(self.installation)
        self.assertEqual(self.client.get(TRUST_URL, secure=True).status_code, 401)
        self.assertEqual(
            self.client.get(TRUST_URL, HTTP_AUTHORIZATION=credential).status_code, 403
        )
        self.assertEqual(
            self.client.get(
                TRUST_URL,
                secure=True,
                HTTP_AUTHORIZATION=self._auth(self._installation()),
            ).status_code,
            404,
        )
        response = self.client.get(
            TRUST_URL, secure=True, HTTP_AUTHORIZATION=credential
        )
        self.assertEqual(response.json(), envelope(revoked))
        self.assertIn("no-store", response["Cache-Control"])
        restored = self._publish(
            license_id=license_id, license_state="REINSTATED", reason="Reviewed"
        )
        self.assertEqual(
            json.loads(bytes(restored.payload))["license_status"][license_id]["state"],
            "REINSTATED",
        )
        self.assertEqual(AuditEvent.objects.filter(action="TRUST_PUBLISHED").count(), 3)

    def test_refuses_unauthorized_updates_and_signing_with_retired_key(self):
        viewer = get_user_model().objects.create_user(username="read-only")
        with self.assertRaises(PermissionDenied):
            publish_trust(
                actor=viewer,
                installation_pk=self.installation.pk,
                activate_keys=["original"],
            )
        self._publish(activate_keys=["original"])
        self._register("replacement")
        self._publish(activate_keys=["replacement"], retire_keys=["original"])
        with self.assertRaisesMessage(ValueError, "not active"):
            self._issue("original", self.issuer)
        with self.assertRaisesMessage(ValueError, "not active"):
            self._issue("replacement", self.issuer)
        with self.assertRaisesMessage(ValueError, "newly registered"):
            self._publish(activate_keys=["original"])
        with self.assertRaisesMessage(ValueError, "not issued for"):
            self._publish(
                license_id=uuid4(), license_state="REVOKED", reason="Wrong binding"
            )

    def test_concurrent_publications_keep_both_changes(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL row locks.")
        self._publish(activate_keys=["original"])
        for key in ("a", "b"):
            self._register(key)
        start = Barrier(2)

        def publish(key):
            try:
                start.wait(timeout=10)
                return self._publish(activate_keys=[key])
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            snapshots = sorted(
                pool.map(publish, ("a", "b")), key=lambda row: row.sequence
            )
        self.assertEqual([row.sequence for row in snapshots], [2, 3])
        self.assertEqual(
            set(json.loads(bytes(snapshots[-1].payload))["keys"]),
            {"original", "a", "b"},
        )
