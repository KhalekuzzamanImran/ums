from uuid import UUID

from apps.alerts.services.interactive import get_numeric_alert
from apps.alerts.services.measurement_monitor import MONITOR_SCHEME
from apps.alerts.services.numeric_evaluation import SCHEME
from apps.business.services.indicators import _datetime, validate_period
from apps.configuration.models import EquipmentAsset
from apps.maintenance.models import WorkOrder, WorkOrderLog
from apps.maintenance.services.orders import authorize_asset, read_work_order
from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied

ALERT_HANDLER = "operations.alert_history.v1"
MAINTENANCE_HANDLER = "operations.work_order.v1"
EQUIPMENT_HISTORY_HANDLER = "operations.equipment_service_history.v1"


def _id(parameters, field):
    value = parameters.get(field)
    if not isinstance(value, str):
        raise ValueError(f"Provide a {field} UUID.")
    return UUID(value)


def authorize_alert_report(user, organization, parameters):
    if not settings.ALERT_API_ENABLED:
        raise PermissionDenied
    try:
        return get_numeric_alert(
            user,
            organization,
            _id(parameters, "alert"),
            site=None,
            location=None,
            schemes=(SCHEME, MONITOR_SCHEME),
        )
    except ObjectDoesNotExist as exc:
        raise PermissionDenied from exc


def authorize_work_order_report(user, organization, parameters):
    if not settings.MAINTENANCE_API_ENABLED:
        raise PermissionDenied
    try:
        return read_work_order(
            user, organization, _id(parameters, "order"), site=None, location=None
        )
    except ObjectDoesNotExist as exc:
        raise PermissionDenied from exc


def _actor(run):
    if not run.requested_by_id or run.trigger_type not in ("MANUAL", "SCHEDULED"):
        raise PermissionDenied
    return run.requested_by


def alert_report_dataset(run):
    from apps.reports.services.core import ReportDataset

    alert = authorize_alert_report(_actor(run), run.organization, run.parameters)
    rows = list(alert.occurrences.order_by("occurred_at", "pk")[:501])
    if len(rows) > 500:
        raise ValueError("The alert exceeds the bounded report history.")
    return ReportDataset(
        ("Time", "Event", "Numeric value", "State"),
        tuple(
            (row.occurred_at.isoformat(), row.occurrence_type, row.numeric_value, row.state_value)
            for row in rows
        ),
    )


def work_order_report_dataset(run):
    from apps.reports.services.core import ReportDataset

    order = authorize_work_order_report(_actor(run), run.organization, run.parameters)
    log = list(order.logs.order_by("pk")[:501])
    if len(log) > 500:
        raise ValueError("The work order exceeds the bounded report history.")
    tasks = [
        ("Task", task.label, task.completed_at.isoformat() if task.completed_at else "", "")
        for task in order.tasks.order_by("number")[:20]
    ]
    entries = [("Event", row.action, row.created_at.isoformat(), row.detail) for row in log]
    return ReportDataset(
        ("Type", "Item", "Time", "Detail"),
        (("Order", order.title, order.due_at.isoformat(), order.status), *tasks, *entries),
    )


def authorize_equipment_history(user, organization, parameters):
    if not settings.MAINTENANCE_API_ENABLED:
        raise PermissionDenied
    start, end = (_datetime(parameters.get(key)) for key in ("start", "end"))
    validate_period(start, end)
    asset = EquipmentAsset.objects.filter(
        device__organization=organization, public_id=_id(parameters, "asset")
    ).first()
    if asset is None:
        raise PermissionDenied
    authorize_asset(user, organization, asset, permission="maintenance.view_workorder")
    entries = list(
        WorkOrderLog.objects.filter(
            work_order__organization=organization,
            work_order__asset=asset,
            created_at__gte=start,
            created_at__lt=end,
        )
        .select_related("work_order")
        .order_by("created_at", "pk")[:501]
    )
    order_ids = {row.work_order.public_id for row in entries}
    if len(entries) > 500 or len(order_ids) > 100:
        raise ValueError("Narrow the equipment service history period.")
    try:
        for order_id in order_ids:
            read_work_order(user, organization, order_id, site=None, location=None)
    except WorkOrder.DoesNotExist as exc:
        raise PermissionDenied from exc
    return entries


def equipment_history_dataset(run):
    from apps.reports.services.core import ReportDataset

    entries = authorize_equipment_history(_actor(run), run.organization, run.parameters)
    return ReportDataset(
        ("Time", "Work order ID", "Title", "Action", "Detail"),
        tuple(
            (
                row.created_at.isoformat(),
                str(row.work_order.public_id),
                row.work_order.title,
                row.action,
                row.detail,
            )
            for row in entries
        ),
    )
