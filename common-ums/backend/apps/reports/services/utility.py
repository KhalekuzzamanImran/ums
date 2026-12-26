from uuid import UUID

from apps.business.models import UtilityRollupRevision
from apps.business.services.indicators import _datetime, validate_period
from apps.business.services.utility_rollups import authorize_utility_rollup, read_utility_rollup
from django.conf import settings
from django.core.exceptions import PermissionDenied

HANDLER_KEY = "utility.rollup_period.v1"


def authorize_utility_report(user, organization, parameters):
    if not settings.UTILITY_ANALYTICS_API_ENABLED:
        raise PermissionDenied
    try:
        rid = UUID(parameters.get("revision"))
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("A metering plan revision UUID is required.") from exc
    start, end = (_datetime(parameters.get(key)) for key in ("start", "end"))
    validate_period(start, end)
    revision = UtilityRollupRevision.objects.filter(
        public_id=rid, organization=organization
    ).first()
    if revision is None:
        raise PermissionDenied
    authorize_utility_rollup(user, organization, revision, site=None, location=None)
    return revision, start, end


def utility_report_dataset(run):
    from apps.reports.services.core import ReportDataset

    if not run.requested_by_id or run.trigger_type not in ("MANUAL", "SCHEDULED"):
        raise PermissionDenied
    revision, start, end = authorize_utility_report(
        run.requested_by, run.organization, run.parameters
    )
    result = read_utility_rollup(
        run.requested_by,
        run.organization,
        revision,
        site=None,
        location=None,
        start=start,
        end=end,
        allow_partial=False,
    )
    columns = ("Source", "Quantity", "Unit", "Completeness", "Share percent")
    rows = [
        (
            f"{result['utility']} {result['operation']}",
            result["quantity"],
            result["unit"],
            result["completeness"],
            None,
        )
    ]
    rows += [
        (site["site"], site["quantity"], result["unit"], site["completeness"], None)
        for site in result["sites"]
    ]
    rows += [
        (
            "/".join(source["boundary"]),
            source["converted_quantity"],
            result["unit"],
            source["completeness"],
            source["share_percent"],
        )
        for source in result["sources"]
    ]
    return ReportDataset(columns, tuple(rows))
