from uuid import UUID

from apps.business.models import EmissionInventoryResult
from apps.business.services.emissions import read_emission_result
from django.conf import settings
from django.core.exceptions import PermissionDenied

HANDLER_KEY = "esg.emission_result.v1"


def authorize_emission_report(user, organization, parameters):
    if not settings.ESG_API_ENABLED:
        raise PermissionDenied
    try:
        rid = UUID(parameters.get("result"))
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("An emissions result UUID is required.") from exc
    result = (
        EmissionInventoryResult.objects.select_related("inventory", "calculation_run")
        .filter(
            public_id=rid,
            inventory__organization=organization,
        )
        .first()
    )
    if result is None:
        raise PermissionDenied
    return read_emission_result(user, organization, result)


def emission_report_dataset(run):
    from apps.reports.services.core import ReportDataset

    if not run.requested_by_id or run.trigger_type not in ("MANUAL", "SCHEDULED"):
        raise PermissionDenied
    result = authorize_emission_report(run.requested_by, run.organization, run.parameters)
    evidence = result.evidence
    rows = [
        (
            f"Scope {evidence['scope']} {evidence['method']}",
            evidence["quantity"],
            evidence["unit"],
            evidence["status"],
            "",
        )
    ]
    rows += [
        (
            item["factor"]["name"],
            item["quantity"],
            evidence["unit"],
            item["status"],
            item["factor"]["source"],
        )
        for item in evidence["activities"]
    ]
    return ReportDataset(("Item", "Quantity", "Unit", "Status", "Factor source"), tuple(rows))
