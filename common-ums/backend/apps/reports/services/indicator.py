from uuid import UUID

from apps.business.models import DerivedMetricValue
from apps.business.services.indicators import read_indicator
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied

HANDLER_KEY = "business.period_indicator.v1"


def authorize_indicator_report(user, organization, parameters):
    raw = parameters.get("result")
    try:
        result_id = UUID(raw)
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("An indicator result UUID is required.") from exc
    if str(result_id) != raw:
        raise ValueError("A canonical indicator result UUID is required.")
    try:
        result = DerivedMetricValue.objects.select_related("formula", "derived_metric").get(
            organization=organization,
            public_id=result_id,
            input_snapshot__format="period-indicator.v1",
        )
        return read_indicator(user, organization, result)
    except ObjectDoesNotExist as exc:
        raise PermissionDenied("Indicator result is unavailable.") from exc


def indicator_report_dataset(run):
    from apps.reports.services.core import ReportDataset

    if not run.requested_by_id or run.trigger_type not in ("MANUAL", "SCHEDULED"):
        raise PermissionDenied("This report requires an interactive requester.")
    result = authorize_indicator_report(run.requested_by, run.organization, run.parameters)
    headers = ("Name", "Start", "End", "Quantity", "Unit", "Quality")
    period = (result.period_start.isoformat(), result.period_end.isoformat())
    final = (
        result.derived_metric.name,
        *period,
        result.value,
        result.input_snapshot["output_unit"],
        result.quality,
    )
    sources = tuple(
        (name, *period, source["quantity"], source["unit"], source["completeness"])
        for name, source in sorted(result.input_snapshot["inputs"].items())
    )
    return ReportDataset(headers, (final, *sources))
