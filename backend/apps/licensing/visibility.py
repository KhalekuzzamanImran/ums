"""Read-only license and protocol entitlement visibility for tenant administrators.

The view never decides anything: each protocol row reports the signed license, the
tenant's own selection and the resulting effective state computed by the same services
that enforce collection. Signing keys, signatures and capacities are not exposed.
"""

from datetime import UTC, datetime

from apps.capabilities.effective import PROTOCOL_FEATURES, effective_capabilities
from apps.capabilities.services import tenant_capabilities
from apps.licensing.continuity import MATRIX, OPERATIONS
from apps.licensing.entitlements import evaluate_license
from apps.organizations.services.administration import require
from django.conf import settings


def tenant_entitlements(user, organization):
    require(user, organization, "organizations.view_organization")
    tenant = organization.tenant
    evaluation = evaluate_license(tenant)
    license = evaluation.license
    licensed = license.features if license else frozenset()
    selected = tenant_capabilities(tenant)[1]
    effective = effective_capabilities(tenant).features
    return {
        "license_state": evaluation.status,
        "expires_at": datetime.fromtimestamp(license.expires_at, UTC) if license else None,
        "grace_days": settings.LICENSE_EXPIRY_GRACE_DAYS,
        "permitted_operations": [op for op in OPERATIONS if op in MATRIX[evaluation.status]],
        "protocols": [
            {
                "protocol": protocol,
                "feature": feature,
                "licensed": feature in licensed,
                "selected": feature in selected,
                "active": feature in effective,
            }
            for protocol, feature in PROTOCOL_FEATURES.items()
        ],
    }
