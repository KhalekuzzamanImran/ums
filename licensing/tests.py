import importlib.util
import json
import sys
from pathlib import Path
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.utils import timezone

from .activation import parse_request
from .issuance import issue
from .models import Customer, EntitlementPlan, Installation


class IssuanceTest(TestCase):
    def test_backend_verifies_vendor_signature(self):
        path = Path(__file__).resolve().parents[2] / "common-ums/backend/apps/licensing/verification.py"
        spec = importlib.util.spec_from_file_location("ums_backend_verifier", path)
        verifier = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = verifier
        sys.path.insert(0, str(path.parents[2]))
        try:
            spec.loader.exec_module(verifier)
        finally:
            sys.path.pop(0)
        customer = Customer.objects.create(name="Synthetic customer")
        installation = Installation.objects.create(customer=customer, installation_id=uuid4(), tenant_id=uuid4())
        plan = EntitlementPlan.objects.create(name="BMS", modules=["bms"], features=["bms.edge"],
                                               device_capacity=10, collector_capacity=2)
        user = get_user_model().objects.create_user(username="reader")
        admin = get_user_model().objects.create_superuser(username="vendor", password=None)
        key = Ed25519PrivateKey.generate()
        options = dict(installation_pk=installation.pk, plan_pk=plan.pk, request_id=uuid4(),
                       expires_at=int(timezone.now().timestamp()) + 300, key_id="test", signer=key)
        options["activation"] = parse_request(json.dumps(dict(
            version=1, operation="activate", last_sequence=None,
            installation_id=str(installation.installation_id), tenant_id=str(installation.tenant_id),
        )).encode())
        with self.assertRaises(PermissionDenied):
            issue(actor=admin, **{**options, "activation": {**options["activation"], "tenant_id": str(uuid4())}})
        with self.assertRaises(PermissionDenied):
            issue(actor=user, **options)
        record = issue(actor=admin, **options)
        self.assertEqual(issue(actor=admin, **options).pk, record.pk)
        trust = dict(trusted_keys={"test": key.public_key()}, installation_id=installation.installation_id)
        verified = verifier.verify_license(bytes(record.payload), bytes(record.signature), **trust)
        self.assertEqual(verified.features, {"bms.edge"})
        self.assertEqual(verified.tenant_id, installation.tenant_id)
        with self.assertRaises(ValueError):
            verifier.verify_license(bytes(record.payload).replace(b"bms.edge", b"bms.read"), bytes(record.signature), **trust)
