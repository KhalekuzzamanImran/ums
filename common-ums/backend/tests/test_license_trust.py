import base64
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from apps.licensing import transport
from apps.licensing.entitlements import evaluate_license
from apps.licensing.models import Installation, LicenseTrustSnapshot
from apps.licensing.services import import_license
from apps.licensing.trust_store import import_trust
from apps.tenancy.models import Tenant
from apps.users.models import User
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.db import connection, connections
from django.utils import timezone

pytestmark = [pytest.mark.postgres, pytest.mark.django_db(transaction=True)]


def b64(raw):
    return base64.b64encode(raw).decode()


def key_info(key, state="ACTIVE"):
    return {"public_key": b64(key.public_key().public_bytes_raw()), "state": state}


def signed(doc, key):
    payload = json.dumps(doc, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
    return json.dumps(
        {"version": 1, "payload": b64(payload), "signature": b64(key.sign(payload))}
    ).encode()


class TrustFixture:
    def __init__(self, settings):
        self.root, self.issuer = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
        self.actor = User.objects.create_superuser(email="licensing@example.test")
        self.installation = Installation.objects.create()
        self.tenant = Tenant.objects.create(code="test-trust", name="Trust test")
        self.now = int(timezone.now().timestamp())
        self.license_id = uuid4()
        self.scope = {
            "installation_id": str(self.installation.public_id),
            "tenant_id": str(self.tenant.public_id),
        }
        self.keys = {"original": key_info(self.issuer)}
        settings.LICENSE_TRUST_ROOT_KEYS = json.dumps({"root": key_info(self.root)["public_key"]})
        self.parameters = {"actor": self.actor, "tenant_id": self.tenant.public_id}

    def snapshot(self, sequence, **changes):
        return {
            "version": 1,
            "algorithm": "Ed25519",
            "kind": "common-ums-trust",
            "root_key_id": "root",
            "sequence": sequence,
            "issued_at": self.now,
            "keys": self.keys,
            "license_status": {},
            **self.scope,
            **changes,
        }

    def license(self, *, issuer=None, key_id="original", sequence=1, license_id=None, expires=None):
        issuer = issuer or self.issuer
        document = {
            "version": 1,
            "algorithm": "Ed25519",
            "key_id": key_id,
            "license_id": str(license_id or self.license_id),
            "sequence": sequence,
            "issued_at": self.now - 60,
            "not_before": self.now - 60,
            "expires_at": expires or self.now + 60,
            "modules": ["bms"],
            "features": ["bms.edge"],
            "device_capacity": 1,
            "collector_capacity": 1,
            **self.scope,
        }
        payload = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
        return import_license(payload, issuer.sign(payload), trusted_keys={}, **self.parameters)

    def apply(self, sequence, **changes):
        return import_trust(
            signed(self.snapshot(sequence, **changes), self.root), **self.parameters
        )

    def revocation(self, state="REVOKED", sequence=1):
        return {
            str(self.license_id): {
                "scope": "LICENSE",
                "license_sequence": sequence,
                "state": state,
                "reason": "Synthetic policy",
            }
        }


@pytest.fixture
def trust(settings):
    return TrustFixture(settings)


def test_revocation_reinstatement_duplicate_and_rollback(trust):
    trust.apply(1)
    trust.license()
    assert evaluate_license(trust.tenant).status == "VALID"
    revoked = trust.apply(2, license_status=trust.revocation())
    assert trust.apply(2, license_status=trust.revocation()).pk == revoked.pk
    assert evaluate_license(trust.tenant).status == "REVOKED"
    with pytest.raises(ValueError, match="revoked"):
        trust.license()
    with pytest.raises(ValueError, match="removed"):
        trust.apply(3)
    with pytest.raises(ValueError, match="roll back"):
        trust.apply(1)
    trust.apply(3, license_status=trust.revocation("REINSTATED"))
    assert evaluate_license(trust.tenant).status == "VALID"
    assert LicenseTrustSnapshot.objects.count() == 3


def test_rejects_unknown_root_tampering_and_wrong_binding(trust):
    for override, signer, match in [
        ({"root_key_id": "attacker"}, trust.root, "Unknown"),
        ({}, Ed25519PrivateKey.generate(), "signature"),
        ({"installation_id": str(uuid4())}, trust.root, "another installation"),
        ({"tenant_id": str(uuid4())}, trust.root, "another installation"),
    ]:
        raw = signed(trust.snapshot(1, **override), signer)
        with pytest.raises(ValueError, match=match):
            import_trust(raw, **trust.parameters)
    assert not LicenseTrustSnapshot.objects.exists()
    trust.apply(1)
    trust.license()
    with pytest.raises(ValueError, match="installed license sequence"):
        trust.apply(2, license_status=trust.revocation(sequence=2))


def test_rotation_requires_explicit_retirement_and_bound_keys(trust):
    trust.apply(1)
    trust.license()
    successor = Ed25519PrivateKey.generate()
    added = {**trust.keys, "successor": key_info(successor)}
    trust.apply(2, keys=added)
    assert evaluate_license(trust.tenant).status == "VALID"
    retired = {**added, "original": key_info(trust.issuer, "RETIRED")}
    trust.apply(3, keys=retired)
    assert evaluate_license(trust.tenant).status == "INVALID"
    with pytest.raises(ValueError, match="Untrusted"):
        trust.license(sequence=2)
    trust.license(issuer=successor, key_id="successor", sequence=2, license_id=uuid4())
    assert evaluate_license(trust.tenant).status == "VALID"
    with pytest.raises(ValueError, match="cannot be reactivated"):
        trust.apply(4, keys=added)


def test_local_expiration_grace_and_revocation_precedence(trust, settings, monkeypatch):
    from datetime import UTC, datetime

    trust.apply(1)
    trust.license(expires=trust.now + 10)
    settings.LICENSE_EXPIRY_GRACE_DAYS = 7
    monkeypatch.setattr(timezone, "now", lambda: datetime.fromtimestamp(trust.now + 11, UTC))
    evaluation = evaluate_license(trust.tenant)
    # Approved continuity policy: the verified document is kept; the status limits its use.
    assert evaluation.status == "GRACE" and evaluation.license is not None
    from apps.capabilities.effective import effective_capabilities

    assert effective_capabilities(trust.tenant).features is not None
    trust.apply(2, license_status=trust.revocation())
    assert evaluate_license(trust.tenant).status == "REVOKED"


def test_concurrent_trust_update_preserves_highest_sequence(trust):
    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row locks.")
    trust.apply(1)
    ready = Barrier(2)

    def apply(seq):
        try:
            ready.wait(timeout=10)
            return trust.apply(seq).sequence
        except ValueError as exc:
            assert seq == 2 and "roll back" in str(exc)
            return None
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(apply, [2, 3]))
    assert outcomes[-1] == 3
    assert LicenseTrustSnapshot.objects.first().sequence == 3


def test_offline_import_and_failed_online_sync_preserve_last_snapshot(trust, monkeypatch, tmp_path):
    from django.core.management import call_command

    path = tmp_path / "vendor-trust.json"
    path.write_bytes(signed(trust.snapshot(1), trust.root))
    call_command(
        "license_exchange",
        "--actor",
        str(trust.actor.public_id),
        "--tenant",
        str(trust.tenant.public_id),
        "--import-trust",
        str(path),
    )

    def unreachable(*args):
        raise transport.VendorUnavailable("Vendor temporarily unavailable.")

    monkeypatch.setattr(transport, "_queue_request", unreachable)
    with pytest.raises(transport.VendorUnavailable):
        transport.synchronize_trust(**trust.parameters)
    assert LicenseTrustSnapshot.objects.get().sequence == 1
