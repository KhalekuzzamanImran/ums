import importlib.util
import json
import sys
from io import StringIO
from pathlib import Path
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from .activation import parse_request
from .edge_protocols import EDGE_PROTOCOL_FEATURES, register_edge_protocol_features
from .forms import PlanForm
from .issuance import issue
from .models import AuditEvent, Customer, EntitlementPlan, Installation, ProductFeature, ProductModule

CODES = [code for code, _ in EDGE_PROTOCOL_FEATURES]


def _backend_verifier():
    path = Path(__file__).resolve().parents[2] / "common-ums/backend/apps/licensing/verification.py"
    spec = importlib.util.spec_from_file_location("ums_backend_verifier_edge", path)
    verifier = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = verifier
    sys.path.insert(0, str(path.parents[2]))
    try:
        spec.loader.exec_module(verifier)
    finally:
        sys.path.pop(0)
    return verifier


class EdgeProtocolCatalogTest(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username="vendor", password=None)
        bms = ProductModule.objects.create(code="bms", label="BMS")
        ProductFeature.objects.create(code="bms.edge", label="BACnet", module=bms)
        self.bacnet_plan = EntitlementPlan.objects.create(
            name="BACnet", modules=["bms"], features=["bms.edge"], device_capacity=10, collector_capacity=2
        )

    def test_registration_is_idempotent_and_grants_nothing(self):
        self.assertEqual(register_edge_protocol_features(self.admin), ["edge", *CODES])
        self.assertEqual(register_edge_protocol_features(self.admin), [])
        self.assertEqual(
            set(ProductFeature.objects.filter(module__code="edge").values_list("code", flat=True)), set(CODES)
        )
        self.assertEqual(AuditEvent.objects.filter(action="catalog.edge_protocols_registered").count(), 1)
        self.bacnet_plan.refresh_from_db()
        self.assertEqual(self.bacnet_plan.features, ["bms.edge"])

    def test_registration_never_reactivates_a_retired_feature(self):
        register_edge_protocol_features(self.admin)
        ProductFeature.objects.filter(code="edge.mqtt").update(active=False)
        register_edge_protocol_features(self.admin)
        self.assertFalse(ProductFeature.objects.get(code="edge.mqtt").active)

    def test_command_requires_catalog_permission(self):
        get_user_model().objects.create_user(username="clerk")
        with self.assertRaisesMessage(CommandError, "may not change the product catalog"):
            call_command("register_edge_protocols", "--actor", "clerk")
        out = StringIO()
        call_command("register_edge_protocols", "--actor", "vendor", stdout=out)
        self.assertEqual(json.loads(out.getvalue())["created"], ["edge", *CODES])

    def test_plans_select_protocols_independently_and_need_the_module(self):
        register_edge_protocol_features(self.admin)
        base = dict(name="Modbus", description="", device_capacity=5, collector_capacity=1, active=True)
        self.assertFalse(PlanForm(data={**base, "modules": ["bms"], "features": ["edge.modbus"]}).is_valid())
        form = PlanForm(data={**base, "modules": ["edge"], "features": ["edge.modbus"]})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().features, ["edge.modbus"])

    def test_signed_protocol_entitlements_verify_in_the_backend(self):
        register_edge_protocol_features(self.admin)
        verifier = _backend_verifier()
        customer = Customer.objects.create(name="Synthetic customer")
        installation = Installation.objects.create(customer=customer, installation_id=uuid4(), tenant_id=uuid4())
        plan = EntitlementPlan.objects.create(
            name="Mixed", modules=["bms", "edge"], features=["bms.edge", "edge.modbus", "edge.snmp.events"],
            device_capacity=10, collector_capacity=2,
        )
        key = Ed25519PrivateKey.generate()
        activation = parse_request(json.dumps(dict(
            version=1, operation="activate", last_sequence=None,
            installation_id=str(installation.installation_id), tenant_id=str(installation.tenant_id),
        )).encode())
        record = issue(
            actor=self.admin, installation_pk=installation.pk, plan_pk=plan.pk, request_id=uuid4(),
            expires_at=int(timezone.now().timestamp()) + 300, key_id="test", signer=key, activation=activation,
        )
        verified = verifier.verify_license(
            bytes(record.payload), bytes(record.signature),
            trusted_keys={"test": key.public_key()}, installation_id=installation.installation_id,
        )
        self.assertEqual(verified.features, {"bms.edge", "edge.modbus", "edge.snmp.events"})
        self.assertEqual(verified.modules, {"bms", "edge"})
        with self.assertRaises(ValueError):
            verifier.verify_license(
                bytes(record.payload).replace(b"edge.snmp.events", b"edge.snmp.xvents"), bytes(record.signature),
                trusted_keys={"test": key.public_key()}, installation_id=installation.installation_id,
            )
