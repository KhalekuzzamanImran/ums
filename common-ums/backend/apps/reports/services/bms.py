from datetime import timedelta
from uuid import UUID

from apps.capabilities.effective import BMS_TELEMETRY, feature_allows_device
from apps.devices.models import Device
from apps.metrics.models import DeviceModelMetric
from apps.reports.services.access import may_run_organization_report
from apps.telemetry.services.bms_read import read_bms
from django.core.exceptions import PermissionDenied
from django.utils import timezone
from django.utils.dateparse import parse_datetime

HANDLER_KEY = "bms.device_history.v1"


def _uuid(params, field):
    value = params.get(field)
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError(f"Invalid {field}.")
    return value


def authorize_bms_report(user, organization, params):
    device_id, metric_id = _uuid(params, "device"), _uuid(params, "metric")
    start, end = (parse_datetime(params.get(field, "")) for field in ("start", "end"))
    if (
        not start
        or not end
        or timezone.is_naive(start)
        or timezone.is_naive(end)
        or not timedelta(0) < end - start <= timedelta(days=31)
    ):
        raise ValueError("Report requires an aware time range of at most 31 days.")
    device = (
        Device.objects.filter(
            organization=organization,
            public_id=device_id,
            is_active=True,
            site__is_active=True,
            device_model__model_metrics__public_id=metric_id,
        )
        .select_related("site", "location")
        .first()
    )
    if device is None:
        raise PermissionDenied("Report device is unavailable.")
    metric_kind = (
        DeviceModelMetric.objects.filter(
            public_id=metric_id, is_active=True, metric__is_active=True
        )
        .values_list("metric__value_type", flat=True)
        .first()
    )
    if metric_kind not in ("NUMERIC", "STATE"):
        raise PermissionDenied("Report metric is unavailable.")
    model = "numerictelemetry" if metric_kind == "NUMERIC" else "statetelemetry"
    permission = f"telemetry.view_{model}"
    if not may_run_organization_report(user, organization, permission) or not feature_allows_device(
        user, organization, device, BMS_TELEMETRY, permission
    ):
        raise PermissionDenied("Organization-wide entitled telemetry access required for a report.")
    return device, metric_id, start, end


def bms_report_dataset(run):
    from apps.reports.services.core import ReportDataset

    if not run.requested_by_id or run.trigger_type not in ("MANUAL", "SCHEDULED"):
        raise PermissionDenied("BMS history requires an interactive requester.")
    device, metric_id, start, end = authorize_bms_report(
        run.requested_by, run.organization, run.parameters
    )
    result = read_bms(
        run.requested_by,
        run.organization,
        device,
        series="history",
        metric_id=metric_id,
        start=start,
        end=end,
        limit=500,
    )
    if result["truncated"]:
        raise ValueError("Narrow the report interval to no more than 500 readings.")
    return ReportDataset(
        ("Observed UTC", "Value", "Unit", "Quality", "Age seconds"),
        tuple(
            (
                row["observed_at"].isoformat(),
                row["value"],
                row["unit"],
                row["quality"],
                row["age_seconds"],
            )
            for row in result["results"]
        ),
    )
