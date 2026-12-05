import base64
import json
import os
import subprocess
from pathlib import Path
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.contrib.auth import get_user_model
from django.test import TestCase, tag
from django.utils import timezone

from .issuance import issue, response
from .models import Customer, EntitlementPlan, Installation


@tag("cross_repository")
class ProductExchange(TestCase):
    def test_vendor_response_imports_into_backend(self):
        if os.environ.get("UMS_QUALIFY_CROSS_REPOSITORY") != "1":
            self.skipTest("Enable the separate backend interpreter integration test.")
        customer = Customer.objects.create(name="Synthetic customer")
        installation = Installation.objects.create(customer=customer, installation_id=uuid4(), tenant_id=uuid4())
        plan = EntitlementPlan.objects.create(name="BMS", modules=["bms"], features=["bms.edge"],
                                               device_capacity=10, collector_capacity=2)
        operator = get_user_model().objects.create_superuser(username="vendor", password=None)
        key = Ed25519PrivateKey.generate()
        record = issue(actor=operator, installation_pk=installation.pk, plan_pk=plan.pk,
                       request_id=uuid4(), expires_at=int(timezone.now().timestamp()) + 300,
                       key_id="test", signer=key)
        fixture = dict(installation=str(installation.installation_id), tenant=str(installation.tenant_id),
                       public_key=base64.b64encode(key.public_key().public_bytes_raw()).decode(),
                       response=response(record))
        test_script = Path(__file__).with_name("backend_qualification.py")
        backend = test_script.resolve().parents[2] / "common-ums"
        env = {**os.environ, "PYTHONPATH": str(backend / "backend")}
        env.pop("VIRTUAL_ENV", None)
        result = subprocess.run(["uv", "run", "--locked", "python", str(test_script.resolve())],
                                cwd=backend, env=env, input=json.dumps(fixture), text=True,
                                capture_output=True, check=False, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("excluded the unlicensed telemetry feature", result.stdout)
