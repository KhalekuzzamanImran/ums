import base64
import json
from dataclasses import dataclass

from apps.licensing.models import InstalledLicense
from apps.licensing.verification import VerifiedLicense, verify_license
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from django.conf import settings
from django.utils import timezone

LICENSE_STATES = ("VALID", "GRACE", "EXPIRED", "UNAVAILABLE", "INVALID", "REVOKED")


@dataclass(frozen=True)
class LicenseEvaluation:
    status: str
    license: VerifiedLicense | None = None


def configured_verification_keys():
    configured = json.loads(settings.LICENSE_VERIFICATION_KEYS)
    if not isinstance(configured, dict):
        raise ValueError("License keys must be a mapping of key identifiers to public keys.")
    return {
        name: Ed25519PublicKey.from_public_bytes(base64.b64decode(value, validate=True))
        for name, value in configured.items()
    }


def evaluate_license(tenant):
    installed = (
        InstalledLicense.objects.select_related("installation").filter(tenant=tenant).first()
    )
    if installed is None:
        return LicenseEvaluation("UNAVAILABLE")
    try:
        license = verify_license(
            bytes(installed.payload),
            bytes(installed.signature),
            trusted_keys=configured_verification_keys(),
            installation_id=installed.installation.public_id,
        )
    except (ValueError, TypeError, AttributeError):
        return LicenseEvaluation("INVALID")
    if (
        license.tenant_id != tenant.public_id
        or license.sequence != installed.sequence
        or license.license_id != installed.vendor_license_id
    ):
        return LicenseEvaluation("INVALID")
    now = int(timezone.now().timestamp())
    if now >= license.expires_at:
        return LicenseEvaluation("EXPIRED")
    if now < license.not_before:
        return LicenseEvaluation("INVALID")
    return LicenseEvaluation("VALID", license)
