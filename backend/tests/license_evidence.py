"""Valid license evidence for tests whose subject is not licensing itself.

Licensed operations (including reports and notifications) need trusted license evidence
(LIC-A04 continuity). Tests that exercise other behaviour declare a VALID evaluation for
specific tenants here; every other tenant keeps its real evaluation (normally UNAVAILABLE).
"""

from uuid import uuid4

from apps.licensing import entitlements
from apps.licensing.entitlements import LicenseEvaluation
from apps.licensing.verification import VerifiedLicense


def licensed(monkeypatch, *tenants, modules=(), features=()):
    granted = {tenant.pk for tenant in tenants}
    real = entitlements.evaluate_license

    def evaluate(tenant):
        if tenant.pk not in granted:
            return real(tenant)
        return LicenseEvaluation(
            "VALID",
            VerifiedLicense(
                license_id=uuid4(),
                tenant_id=tenant.public_id,
                sequence=1,
                issued_at=0,
                not_before=0,
                expires_at=2**31 - 1,
                modules=frozenset(modules),
                features=frozenset(features),
                device_capacity=0,
                collector_capacity=0,
            ),
        )

    monkeypatch.setattr(entitlements, "evaluate_license", evaluate)
