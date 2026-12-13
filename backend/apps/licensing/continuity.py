"""License continuity: which operations each local license state permits (LIC-A04).

Approved policy (owner directive, 2026-12-13), enforced here and only here:

- VALID: every licensed operation, subject to all other authorization.
- GRACE (ordinary expiry, within LICENSE_EXPIRY_GRACE_DAYS, engineering default 7):
  established collection, telemetry submission, replay, live and historical reads,
  dashboards, alerts, notifications, report generation and download continue, as does
  explicitly authorized maintenance of existing configuration. No entitlement expansion
  (that needs a new signed license, which ends grace), no new device or collector
  allocation, no new operational configuration.
- EXPIRED (after grace): authorized read-only historical data and existing report
  downloads only, plus renewal and recovery. Ingestion, collection activation, replay,
  operational configuration changes and new report generation are refused.
- INVALID, REVOKED, UNAVAILABLE (missing trusted evidence): fail closed for licensed
  operations; licensing and recovery only. No grace.

Local evaluation never consults the vendor service, so an unreachable vendor cannot
invalidate a locally valid trusted signed license. Nothing here deletes data or issues
equipment commands, and collectors keep unacknowledged observations in their buffers.
"""

from apps.licensing.entitlements import evaluate_license
from django.core.exceptions import PermissionDenied

OPERATIONS = (
    "collection",
    "ingestion",
    "replay",
    "live_read",
    "history",
    "dashboards",
    "alerts",
    "notifications",
    "operations",
    "report_generation",
    "report_download",
    "config_maintenance",
    "config_change",
    "device_allocation",
    "collector_allocation",
    "entitlement_expansion",
    "license_recovery",
)
_RECOVERY = frozenset({"license_recovery"})
MATRIX = {
    "VALID": frozenset(OPERATIONS),
    "GRACE": frozenset(OPERATIONS)
    - {"config_change", "device_allocation", "collector_allocation", "entitlement_expansion"},
    "EXPIRED": frozenset({"history", "dashboards", "report_download", "license_recovery"}),
    "INVALID": _RECOVERY,
    "REVOKED": _RECOVERY,
    "UNAVAILABLE": _RECOVERY,
}


class LicenseContinuityDenied(PermissionDenied):
    def __init__(self, status, operation):
        self.status, self.operation = status, operation
        super().__init__(f"The {status.lower()} license does not permit {operation}.")


def _check(operation):
    if operation not in OPERATIONS:
        raise ValueError(f"Unknown licensed operation: {operation}.")


def status_allows(status, operation):
    _check(operation)
    return operation in MATRIX[status]


def allows(tenant, operation):
    """Whether the tenant's current local license state permits a licensed operation."""
    return status_allows(evaluate_license(tenant).status, operation)


def require(tenant, operation):
    status = evaluate_license(tenant).status
    if not status_allows(status, operation):
        raise LicenseContinuityDenied(status, operation)
    return status


def platform_operation_allowed(tenant, operation):
    """For platform functions that no license feature governs (reports, notifications).

    A tenant without installed license evidence keeps today's behaviour for them: making
    every tenant require a license is an open owner decision. Once evidence is installed,
    the continuity matrix applies, including fail-closed for invalid or revoked evidence.
    """
    status = evaluate_license(tenant).status
    return status == "UNAVAILABLE" or status_allows(status, operation)


def require_platform_operation(tenant, operation):
    status = evaluate_license(tenant).status
    if status != "UNAVAILABLE" and not status_allows(status, operation):
        raise LicenseContinuityDenied(status, operation)
