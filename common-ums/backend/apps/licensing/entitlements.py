from dataclasses import dataclass

from apps.licensing.models import InstalledLicense
from apps.licensing.trust import is_revoked, snapshot_keys
from apps.licensing.trust_store import current_trust, verified_snapshot
from apps.licensing.verification import VerifiedLicense, verification_keys, verify_license
from django.conf import settings
from django.utils import timezone

LICENSE_STATES = ("VALID", "GRACE", "EXPIRED", "UNAVAILABLE", "INVALID", "REVOKED")


@dataclass(frozen=True)
class LicenseEvaluation:
    status: str
    license: VerifiedLicense | None = None


def configured_verification_keys():
    return verification_keys(settings.LICENSE_VERIFICATION_KEYS)


def evaluate_license(tenant):
    installed = (
        InstalledLicense.objects.select_related("installation").filter(tenant=tenant).first()
    )
    if installed is None:
        return LicenseEvaluation("UNAVAILABLE")
    try:
        trust = current_trust(tenant, installed.installation)
        document = verified_snapshot(trust) if trust else None
        license = verify_license(
            bytes(installed.payload),
            bytes(installed.signature),
            trusted_keys=snapshot_keys(document) if document else configured_verification_keys(),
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
    if document and is_revoked(document, license.license_id, license.sequence):
        return LicenseEvaluation("REVOKED")
    now = int(timezone.now().timestamp())
    if now >= license.expires_at:
        # The verified document is kept so that continuity (apps.licensing.continuity)
        # can permit the operations the state allows; the status decides which.
        if now < license.expires_at + settings.LICENSE_EXPIRY_GRACE_DAYS * 86400:
            return LicenseEvaluation("GRACE", license)
        return LicenseEvaluation("EXPIRED", license)
    if now < license.not_before:
        return LicenseEvaluation("INVALID")
    return LicenseEvaluation("VALID", license)
