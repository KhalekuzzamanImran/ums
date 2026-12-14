"""Vendor console and installation online-activation queue (LIC-A05..A07)."""

import base64
import hashlib
import json
import os
import re
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection, connections
from django.test import Client, TestCase, TransactionTestCase
from django.utils import timezone

from .models import (
    ActivationRecord,
    AuditEvent,
    Customer,
    EntitlementPlan,
    Installation,
    InstallationCredential,
    Issuance,
    LicenseTrustSnapshot,
    OnlineActivationRequest,
    ProductFeature,
    ProductModule,
    SigningKey,
)
from .test_api import _signing_environment
from .trust import publish_trust
from .workflows import license_state, review_online_request, submit_online_request, token_digest

SUBMIT = "/api/v1/installation/activation-requests/"


def _grant(user, *codenames):
    user.user_permissions.add(*Permission.objects.filter(content_type__app_label="licensing", codename__in=codenames))


def _expiry(days=30):
    return (timezone.now() + timedelta(days=days)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M")


class ConsoleFixture(TestCase):
    def setUp(self):
        self.key = _signing_environment(self)
        users = get_user_model()
        self.operator = users.objects.create_user(username="operator", password="synthetic-pass-1")
        _grant(
            self.operator,
            *[
                f"{verb}_{model}"
                for model in (
                    "customer",
                    "installation",
                    "entitlementplan",
                    "productmodule",
                    "productfeature",
                    "issuance",
                    "activationrecord",
                    "signingkey",
                    "auditevent",
                    "apicredential",
                    "installationcredential",
                    "onlineactivationrequest",
                )
                for verb in ("view", "add", "change")
            ],
            "sign_license",
            "export_license",
            "review_onlineactivationrequest",
        )
        self.viewer = users.objects.create_user(username="viewer", password="synthetic-pass-2")
        _grant(self.viewer, "view_customer", "view_installation", "view_issuance")
        self.client = Client()
        self.client.force_login(self.operator)
        self.module = ProductModule.objects.create(code="bms", label="BMS")
        ProductFeature.objects.create(code="bms.edge", label="Edge", module=self.module)
        ProductFeature.objects.create(code="bms.telemetry", label="Telemetry", module=self.module)
        self.customer = Customer.objects.create(name="Synthetic customer")
        self.installation = Installation.objects.create(
            customer=self.customer, installation_id=uuid4(), tenant_id=uuid4(), label="Plant"
        )
        self.plan = EntitlementPlan.objects.create(
            name="BMS", modules=["bms"], features=["bms.edge"], device_capacity=10, collector_capacity=2
        )

    def request_json(self, operation="activate", last=None, installation=None):
        installation = installation or self.installation
        return json.dumps(
            dict(
                version=1,
                operation=operation,
                last_sequence=last,
                installation_id=str(installation.installation_id),
                tenant_id=str(installation.tenant_id),
            )
        )

    def activate(self, raw=None, request_id=None, days=30):
        return self.client.post(
            "/console/activate/",
            {
                "activation_request": raw or self.request_json(),
                "plan": self.plan.pk,
                "expires_at": _expiry(days),
                "request_id": str(request_id or uuid4()),
            },
        )


class ConsoleAccessTest(ConsoleFixture):
    def test_anonymous_is_sent_to_login_and_missing_permissions_are_forbidden(self):
        anonymous = Client()
        response = anonymous.get("/console/customers/")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("/console/login/"))
        viewer = Client()
        viewer.force_login(self.viewer)
        self.assertEqual(viewer.get("/console/customers/").status_code, 200)
        for url in ("/console/activate/", "/console/keys/", "/console/audit/", "/console/plans/new/"):
            self.assertEqual(viewer.get(url).status_code, 403, url)
        self.assertEqual(viewer.post("/console/customers/new/", {"name": "X"}).status_code, 403)
        self.assertFalse(Customer.objects.filter(name="X").exists())
        # Navigation only shows what the operator may open.
        page = viewer.get("/console/").content.decode()
        self.assertIn("Customers", page)
        self.assertNotIn("Activate / renew", page)

    def test_console_writes_require_csrf_and_login_works(self):
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.operator)
        self.assertEqual(strict.post("/console/customers/new/", {"name": "Forged"}).status_code, 403)
        login = Client()
        self.assertEqual(
            login.post("/console/login/", {"username": "operator", "password": "wrong"}).status_code, 200
        )
        response = login.post("/console/login/", {"username": "operator", "password": "synthetic-pass-1"})
        self.assertEqual(response.status_code, 302)


class ConsoleAdministrationTest(ConsoleFixture):
    def test_customer_and_installation_lifecycle_is_audited(self):
        response = self.client.post(
            "/console/customers/new/", {"name": "Acme Synthetic", "contact_email": "ops@example.test", "active": "on"}
        )
        customer = Customer.objects.get(name="Acme Synthetic")
        self.assertRedirects(response, f"/console/customers/{customer.pk}/")
        binding = {"installation_id": str(uuid4()), "tenant_id": str(uuid4()), "label": "Main", "active": "on"}
        self.client.post(f"/console/customers/{customer.pk}/installations/new/", binding)
        installation = Installation.objects.get(customer=customer)
        # A duplicate binding is refused.
        again = self.client.post(f"/console/customers/{customer.pk}/installations/new/", binding)
        self.assertContains(again, "already registered")
        self.client.post(f"/console/customers/{customer.pk}/edit/", {"name": "Acme Synthetic", "active": ""})
        self.assertFalse(Customer.objects.get(pk=customer.pk).active)
        actions = set(AuditEvent.objects.values_list("action", flat=True))
        self.assertTrue({"customer.created", "installation.created", "customer.changed"} <= actions)
        self.assertContains(self.client.get(f"/console/installations/{installation.pk}/"), "Main")
        self.assertContains(self.client.get("/console/customers/?q=acme"), "Acme Synthetic")

    def test_plans_only_reference_active_catalog_codes(self):
        self.client.post("/console/catalog/", {"kind": "module", "module-code": "utility", "module-label": "Utility"})
        self.assertTrue(ProductModule.objects.filter(code="utility").exists())
        bad = self.client.post("/console/catalog/", {"kind": "module", "module-code": "Bad Code", "module-label": "x"})
        self.assertEqual(bad.status_code, 200)
        self.assertFalse(ProductModule.objects.filter(label="x").exists())
        plan = {"name": "Edge", "modules": ["bms"], "device_capacity": 5, "collector_capacity": 1, "active": "on"}
        orphan = self.client.post("/console/plans/new/", {**plan, "modules": [], "features": ["bms.edge"]})
        self.assertContains(orphan, "outside the plan")
        self.client.post("/console/plans/new/", {**plan, "features": ["bms.telemetry", "bms.edge"]})
        created = EntitlementPlan.objects.get(name="Edge")
        self.assertEqual(created.features, ["bms.edge", "bms.telemetry"])
        feature = ProductFeature.objects.get(code="bms.telemetry")
        self.client.post(f"/console/catalog/feature/{feature.pk}/toggle/")
        retired = self.client.post(f"/console/plans/{created.pk}/", {**plan, "features": ["bms.telemetry"]})
        self.assertEqual(retired.status_code, 200)  # inactive codes are no longer selectable
        self.assertEqual(EntitlementPlan.objects.get(pk=created.pk).features, ["bms.edge", "bms.telemetry"])


class ConsoleIssuanceTest(ConsoleFixture):
    def test_offline_activation_renewal_export_and_inventory(self):
        request_id = uuid4()
        response = self.activate(request_id=request_id)
        issued = Issuance.objects.get()
        self.assertRedirects(response, f"/console/licenses/{issued.pk}/")
        # Resubmitting the same form (same hidden request ID) shows the same document.
        self.activate(request_id=request_id)
        self.assertEqual(Issuance.objects.count(), 1)
        replay = self.activate()
        self.assertContains(replay, "sequence does not match", status_code=200)
        self.activate(raw=self.request_json("renew", 1), days=60)
        renewal = Issuance.objects.get(sequence=2)
        self.assertEqual(
            list(ActivationRecord.objects.order_by("pk").values_list("outcome", flat=True)),
            ["ISSUED", "REPLAYED", "CONFLICT", "ISSUED"],
        )
        export = self.client.get(f"/console/licenses/{renewal.pk}/export/")
        self.assertEqual(export["Cache-Control"], "no-store")
        self.assertIn("attachment", export["Content-Disposition"])
        document = json.loads(export.content)
        payload = base64.b64decode(document["payload"])
        self.key.public_key().verify(base64.b64decode(document["signature"]), payload)
        self.assertEqual(json.loads(payload)["sequence"], 2)
        self.assertTrue(AuditEvent.objects.filter(action="license.exported").exists())
        self.assertEqual(license_state(issued, latest_sequence=2), "SUPERSEDED")
        self.assertEqual(license_state(renewal, latest_sequence=2), "CURRENT")
        later = timezone.now() + timedelta(days=61)
        self.assertEqual(license_state(renewal, now=later, latest_sequence=2), "EXPIRED")
        inventory = self.client.get("/console/licenses/?state=CURRENT").content.decode()
        self.assertEqual(len(re.findall(r'class="badge CURRENT"', inventory)), 1)
        self.assertNotContains(self.client.get("/console/licenses/?expiring=30"), "badge CURRENT")
        self.assertContains(self.client.get("/console/licenses/?expiring=61"), "badge CURRENT")
        viewer = Client()
        viewer.force_login(self.viewer)
        self.assertEqual(viewer.get(f"/console/licenses/{renewal.pk}/export/").status_code, 403)
        self.assertEqual(viewer.get(f"/console/licenses/{renewal.pk}/").status_code, 200)

    def test_issued_bindings_are_frozen_and_inactive_customers_cannot_be_signed(self):
        self.activate()
        page = self.client.get(f"/console/installations/{self.installation.pk}/edit/").content.decode()
        self.assertRegex(page, r'name="installation_id"[^>]*disabled')
        self.client.post(
            f"/console/installations/{self.installation.pk}/edit/",
            {"installation_id": str(uuid4()), "tenant_id": str(uuid4()), "label": "Renamed", "active": "on"},
        )
        refreshed = Installation.objects.get(pk=self.installation.pk)
        self.assertEqual((refreshed.label, refreshed.installation_id), ("Renamed", self.installation.installation_id))
        Customer.objects.filter(pk=self.customer.pk).update(active=False)
        denied = self.activate(raw=self.request_json("renew", 1))
        self.assertContains(denied, "Not authorized")
        self.assertEqual(Issuance.objects.count(), 1)

    def test_past_expiry_and_malformed_requests_are_rejected(self):
        past = (timezone.now() - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
        response = self.client.post(
            "/console/activate/",
            {"activation_request": self.request_json(), "plan": self.plan.pk, "expires_at": past, "request_id": str(uuid4())},
        )
        self.assertContains(response, "future expiry")
        self.assertContains(self.activate(raw="{not json"), "must be JSON")
        self.assertFalse(Issuance.objects.exists())


class SigningKeyTest(ConsoleFixture):
    def test_registration_and_signer_metadata_never_include_private_material(self):
        public = base64.b64encode(self.key.public_key().public_bytes_raw()).decode()
        self.client.post("/console/keys/", {"key_id": "test-key", "public_key": public})
        key = SigningKey.objects.get()
        page = self.client.get("/console/keys/").content.decode()
        self.assertIn("Registered", page)
        self.assertIn(key.fingerprint, page)
        self.assertIn(json.dumps({"test-key": public}, indent=2).replace('"', "&quot;"), page)
        private = base64.b64encode(self.key.private_bytes_raw()).decode()
        for url in ("/console/", "/console/keys/", "/console/audit/"):
            self.assertNotIn(private, self.client.get(url).content.decode(), url)
        self.assertContains(self.client.post("/console/keys/", {"key_id": "test-key", "public_key": public}), "already registered")
        self.assertContains(self.client.post("/console/keys/", {"key_id": "other", "public_key": "AAAA"}), "32-byte")
        self.assertEqual(SigningKey.objects.count(), 1)


class OnlineActivationTest(ConsoleFixture):
    def setUp(self):
        super().setUp()
        response = self.client.post(f"/console/installations/{self.installation.pk}/credentials/")
        self.token = re.search(r'<code id="token">([^<]+)</code>', response.content.decode()).group(1)
        self.assertEqual(InstallationCredential.objects.get().digest, token_digest(self.token))
        self.machine = Client()

    def submit(self, raw=None, request_id=None, token=None):
        return self.machine.post(
            SUBMIT,
            json.dumps({"activation_request": raw or self.request_json(), "request_id": str(request_id or uuid4())}),
            content_type="application/json",
            secure=True,
            HTTP_AUTHORIZATION=f"Installation {token or self.token}",
        )

    def status(self, request_id, token=None):
        return self.machine.get(
            f"{SUBMIT}{request_id}/", secure=True, HTTP_AUTHORIZATION=f"Installation {token or self.token}"
        )

    def test_installation_submits_vendor_reviews_and_installation_collects(self):
        request_id = uuid4()
        first = self.submit(request_id=request_id)
        self.assertEqual(first.status_code, 202)
        self.assertEqual(first.json()["status"], "PENDING")
        self.assertEqual(self.submit(request_id=request_id).status_code, 200)  # idempotent retry
        self.assertEqual(self.submit(raw=self.request_json("renew", 4), request_id=request_id).status_code, 409)
        self.assertEqual(OnlineActivationRequest.objects.count(), 1)
        queued = OnlineActivationRequest.objects.get()
        self.assertEqual(self.status(request_id).json()["status"], "PENDING")
        incomplete = self.client.post(f"/console/online/{queued.pk}/", {"decision": "approve"})
        self.assertContains(incomplete, "needs a plan")
        self.client.post(
            f"/console/online/{queued.pk}/", {"decision": "approve", "plan": self.plan.pk, "expires_at": _expiry()}
        )
        body = self.status(request_id).json()
        self.assertEqual((body["status"], body["sequence"]), ("ISSUED", 1))
        payload = base64.b64decode(body["response"]["payload"])
        self.key.public_key().verify(base64.b64decode(body["response"]["signature"]), payload)
        self.assertEqual(json.loads(payload)["installation_id"], str(self.installation.installation_id))
        self.assertEqual(Issuance.objects.get().request_id, request_id)
        with self.assertRaisesMessage(ValueError, "already been reviewed"):
            review_online_request(actor=self.operator, pk=queued.pk, approve=False, reason="late")

    def test_rejection_isolation_and_credential_revocation(self):
        request_id = uuid4()
        self.submit(request_id=request_id)
        queued = OnlineActivationRequest.objects.get()
        self.assertContains(self.client.post(f"/console/online/{queued.pk}/", {"decision": "reject"}), "reason")
        self.client.post(f"/console/online/{queued.pk}/", {"decision": "reject", "reason": "Unpaid synthetic invoice"})
        self.assertEqual(self.status(request_id).json(), {
            "request_id": str(request_id), "status": "REJECTED", "operation": "activate", "reason": "Unpaid synthetic invoice",
        })
        self.assertFalse(Issuance.objects.exists())
        other = Installation.objects.create(customer=self.customer, installation_id=uuid4(), tenant_id=uuid4())
        # An installation cannot submit for another binding or read another's request.
        self.assertEqual(self.submit(raw=self.request_json(installation=other)).status_code, 403)
        other_token = re.search(
            r'<code id="token">([^<]+)</code>',
            self.client.post(f"/console/installations/{other.pk}/credentials/").content.decode(),
        ).group(1)
        self.assertEqual(self.status(request_id, token=other_token).status_code, 404)
        insecure = Client().post(SUBMIT, "{}", content_type="application/json", HTTP_AUTHORIZATION=f"Installation {self.token}")
        self.assertEqual(insecure.status_code, 403)
        self.assertEqual(self.submit(token="x" * 40).status_code, 401)
        credential = InstallationCredential.objects.get(installation=self.installation)
        self.client.post(f"/console/installation-credentials/{credential.pk}/revoke/")
        self.assertEqual(self.submit().status_code, 401)
        self.assertEqual(self.status(request_id).status_code, 401)
        # Vendor tokens are not installation tokens.
        self.assertEqual(
            self.machine.get(f"{SUBMIT}{request_id}/", secure=True, HTTP_AUTHORIZATION=f"Vendor {other_token}").status_code,
            401,
        )
        reviewer = Client()
        reviewer.force_login(self.viewer)
        self.assertEqual(reviewer.get("/console/online/").status_code, 403)

    def test_vendor_api_credentials_are_created_for_the_signed_in_operator_only(self):
        response = self.client.post("/console/credentials/new/", {"name": "automation"})
        token = re.search(r'<code id="token">([^<]+)</code>', response.content.decode()).group(1)
        from .models import ApiCredential

        credential = ApiCredential.objects.get()
        self.assertEqual((credential.operator, credential.digest), (self.operator, token_digest(token)))
        self.assertNotContains(self.client.get("/console/credentials/"), token)
        self.client.post(f"/console/credentials/{credential.pk}/revoke/")
        self.assertFalse(ApiCredential.objects.get().active)
        self.assertTrue(
            datetime.now(UTC) - AuditEvent.objects.get(action="api_credential.revoked").created_at < timedelta(minutes=1)
        )


@unittest.skipUnless(
    os.environ.get("VENDOR_TEST_DATABASE") == "postgres", "Requires the disposable PostgreSQL database."
)
class ConcurrentReviewTest(TransactionTestCase):
    def test_simultaneous_approvals_issue_one_license(self):
        self.assertEqual(connection.vendor, "postgresql")
        _signing_environment(self)
        operators = []
        for index in range(4):
            user = get_user_model().objects.create_user(username=f"reviewer{index}")
            _grant(user, "review_onlineactivationrequest", "sign_license")
            operators.append(user)
        customer = Customer.objects.create(name="Synthetic customer")
        installation = Installation.objects.create(customer=customer, installation_id=uuid4(), tenant_id=uuid4())
        plan = EntitlementPlan.objects.create(
            name="BMS", modules=["bms"], features=["bms.edge"], device_capacity=10, collector_capacity=2
        )
        raw = json.dumps(dict(version=1, operation="activate", last_sequence=None,
                              installation_id=str(installation.installation_id),
                              tenant_id=str(installation.tenant_id))).encode()
        queued, _ = submit_online_request(installation=installation, raw=raw, request_id=uuid4())
        expires = int(timezone.now().timestamp()) + 86400
        ready = Barrier(4)

        def approve(operator):
            try:
                ready.wait(timeout=10)
                return review_online_request(
                    actor=get_user_model().objects.get(pk=operator.pk), pk=queued.pk, approve=True,
                    plan_pk=plan.pk, expires_at=expires,
                ).status
            except ValueError:
                return "reviewed"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(approve, operators))
        self.assertEqual(Issuance.objects.count(), 1)
        self.assertEqual(OnlineActivationRequest.objects.get().status, "ISSUED")
        self.assertIn(200, results)


class ConsoleTrustTest(ConsoleFixture):
    """Revocation and reinstatement from the license page through a signed trust snapshot."""

    def _trust_root(self):
        root = Ed25519PrivateKey.generate()
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pem") as handle:
            handle.write(root.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
        names = ("VENDOR_TRUST_ROOT_KEY_FILE", "VENDOR_TRUST_ROOT_KEY_ID")
        previous = {name: os.environ.get(name) for name in names}
        os.environ.update(VENDOR_TRUST_ROOT_KEY_FILE=handle.name, VENDOR_TRUST_ROOT_KEY_ID="test-root")

        def restore():
            for name, value in previous.items():
                os.environ.pop(name, None) if value is None else os.environ.__setitem__(name, value)
            os.unlink(handle.name)

        self.addCleanup(restore)
        return root

    def test_revoke_and_reinstate_need_the_trust_permission_and_a_reason(self):
        self.activate()
        issued = Issuance.objects.get()
        page = f"/console/licenses/{issued.pk}/"
        action = f"/console/licenses/{issued.pk}/trust/"
        # The ordinary operator has no trust permission: no control, and a forced POST is refused.
        self.assertNotContains(self.client.get(page), "Revoke license")
        self.assertEqual(self.client.post(action, {"action": "revoke", "reason": "x"}).status_code, 403)
        _grant(self.operator, "publish_license_trust")
        self.operator = get_user_model().objects.get(pk=self.operator.pk)
        self.client.force_login(self.operator)
        # Without a configured trust root nothing is published.
        response = self.client.post(action, {"action": "revoke", "reason": "Contract ended"}, follow=True)
        self.assertContains(response, "trust signer is unavailable")
        root = self._trust_root()
        # Deployment precondition: the installation's trust snapshot activates the signing key.
        public = self.key.public_key().public_bytes_raw()
        SigningKey.objects.create(
            key_id="test-key", public_key=base64.b64encode(public).decode(),
            fingerprint=hashlib.sha256(public).hexdigest(), registered_by=self.operator,
        )
        publish_trust(actor=self.operator, installation_pk=self.installation.pk, activate_keys=["test-key"])
        self.assertContains(self.client.post(action, {"action": "revoke", "reason": ""}, follow=True),
                            "require a supported state and a reason")
        revoked = self.client.post(action, {"action": "revoke", "reason": "Contract ended"}, follow=True)
        self.assertContains(revoked, 'data-testid="trust-state">REVOKED')
        self.assertContains(revoked, "Reinstate license")
        snapshot = LicenseTrustSnapshot.objects.first()
        self.assertEqual(snapshot.sequence, 2)
        root.public_key().verify(bytes(snapshot.signature), bytes(snapshot.payload))
        state = json.loads(bytes(snapshot.payload))["license_status"][issued.document["license_id"]]
        self.assertEqual((state["state"], state["license_sequence"]), ("REVOKED", 1))
        reinstated = self.client.post(action, {"action": "reinstate", "reason": "Paid"}, follow=True)
        self.assertContains(reinstated, 'data-testid="trust-state">REINSTATED')
        self.assertEqual(LicenseTrustSnapshot.objects.count(), 3)
        self.assertEqual(self.client.post(action, {"action": "delete", "reason": "x"}).status_code, 403)
        self.assertEqual(AuditEvent.objects.filter(action__contains="trust").count(), 3)
