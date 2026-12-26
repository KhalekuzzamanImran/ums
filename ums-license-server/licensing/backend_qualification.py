"""Run from the sibling backend's locked interpreter with a fixture on stdin."""

import json
import os
import sys

os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings.test"

from django.conf import settings

settings.DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
fixture = json.load(sys.stdin)
settings.LICENSE_VERIFICATION_KEYS = json.dumps({fixture.get("key_id", "test"): fixture["public_key"]})
settings.LICENSE_TRUST_ROOT_KEYS = json.dumps(
    fixture.get("trust_roots") or {"trust-root": fixture["root_key"]}
)

import django

django.setup()

from apps.capabilities.effective import effective_capabilities
from apps.capabilities.services import configure_tenant, publish_catalog
from apps.licensing.entitlements import configured_verification_keys, evaluate_license
from apps.licensing.exchange import parse_activation_response
from apps.licensing.models import Installation
from apps.licensing.services import import_license
from apps.licensing.transport import synchronize_trust
from apps.licensing.trust_store import import_trust
from apps.tenancy.models import Tenant
from apps.users.models import User
from django.core.management import call_command

for app_label in ("licensing", "audit", "capabilities"):
    call_command("migrate", app_label, verbosity=0, interactive=False)
admin = User.objects.create_superuser(email="integration@example.test")
tenant = Tenant.objects.create(code="integration", name="Synthetic integration", public_id=fixture["tenant"])
Installation.objects.create(public_id=fixture["installation"])
publish_catalog({
    "modules": [{"code": "bms", "label": "BMS"}],
    "features": [{"code": code, "module": "bms", "label": code} for code in ("bms.edge", "bms.telemetry")],
}, actor=admin)
configure_tenant(tenant.public_id, actor=admin, modules=["bms"], features=["bms.edge", "bms.telemetry"])
payload, signature = parse_activation_response(json.dumps(fixture["response"]).encode())
saved = import_license(payload, signature, actor=admin, tenant_id=tenant.public_id,
                       trusted_keys=configured_verification_keys())
effective = effective_capabilities(tenant)
assert saved.sequence == 1
assert effective.modules == {"bms"}
assert set(effective.features) == {"bms.edge"}
assert effective.device_capacity == 10
assert effective.collector_capacity == 2
print("Backend imported vendor response and excluded the unlicensed telemetry feature.")
if "snapshots" in fixture:
    for snapshot, expected in zip(fixture["snapshots"], ("VALID", "REVOKED", "VALID"), strict=True):
        import_trust(json.dumps(snapshot).encode(), actor=admin, tenant_id=tenant.public_id)
        assert evaluate_license(tenant).status == expected
        assert bool(effective_capabilities(tenant).modules) == (expected == "VALID")
    print("Backend applied signed revocation and reinstatement snapshots.")
if "trust_endpoint" in fixture:
    settings.LICENSE_VENDOR_QUEUE_ENDPOINT = fixture["trust_endpoint"]
    settings.LICENSE_VENDOR_CA_FILE = fixture["ca_file"]
    settings.LICENSE_VENDOR_CREDENTIAL_FILE = fixture["credential_file"]
    synced = synchronize_trust(actor=admin, tenant_id=tenant.public_id)
    assert synced.sequence == 1 and evaluate_license(tenant).status == "VALID"
    print("Backend synchronized authenticated signed trust over verified HTTPS.")
