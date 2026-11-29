from collections import Counter
from datetime import timedelta
from uuid import UUID

from apps.alerts.models import AlertInstance, AlertOccurrence, AlertSeverity, AlertStatus
from apps.alerts.services.interactive import get_numeric_alert
from apps.alerts.services.measurement_monitor import MONITOR_SCHEME
from apps.alerts.services.numeric_evaluation import SCHEME
from apps.capabilities.effective import feature_allows_device
from apps.maintenance.models import WorkOrder, WorkOrderStatus
from apps.maintenance.services.orders import ACTIVE, read_work_order
from apps.notifications.models import NotificationDelivery
from apps.notifications.services.reliable_delivery import delivery_ownership
from apps.notifications.services.routing import FEATURE as NOTIFICATION_FEATURE
from apps.notifications.services.routing import recipient_address
from apps.workspace.indicator_dashboards import validate_bound_dashboards
from apps.workspace.operation_queries import authorized_operation_rows, validate_query
from apps.workspace.services import _published
from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.db.models import Count
from django.utils import timezone

ALERTS = {"active_alerts", "critical_alerts", "unacknowledged_alerts", "alert_severity"}
ORDERS = {"open_work_orders", "overdue_work_orders", "work_order_status"}
TRENDS = {"alert_trend", "recent_alerts"}
ALERTS |= TRENDS
KINDS = ALERTS | ORDERS | {"unread_notifications"}
RECENT_LIMIT = 10
SCHEMES = (SCHEME, MONITOR_SCHEME)
SOURCE_LIMIT = 20
INBOX_LIMIT = 100


def validate_operations_dashboards(organization, dashboards):
    def bind(widget):
        kind = widget["kind"]
        if not isinstance(kind, str) or kind not in KINDS:
            raise ValueError("Use a registered operational widget.")
        if "filters" in widget:
            validate_query(
                organization,
                widget["filters"],
                orders=kind in ORDERS,
                inbox=kind == "unread_notifications",
                trend=kind == "alert_trend",
            )
            return
        if kind in TRENDS:
            raise ValueError("Trend and recent-event widgets require filters.")
        sources = widget["sources"]
        if not isinstance(sources, list) or not 1 <= len(sources) <= SOURCE_LIMIT:
            raise ValueError("Use a registered operational widget and one to twenty sources.")
        try:
            if any(not isinstance(value, str) or str(UUID(value)) != value for value in sources):
                raise ValueError
            if len(set(sources)) != len(sources):
                raise ValueError
        except ValueError as exc:
            raise ValueError("Sources must be distinct canonical UUIDs.") from exc
        model = WorkOrder if kind in ORDERS else AlertInstance
        rows = model.objects.filter(organization=organization, public_id__in=sources)
        if model is AlertInstance:
            rows = rows.filter(context__evaluator__in=SCHEMES, device__isnull=False)
        if rows.count() != len(sources):
            raise ValueError("A widget source is unavailable in this organization.")

    validate_bound_dashboards(dashboards, ({"kind", "sources"}, {"kind", "filters"}), bind)


def _sources(request, widget):
    kind = widget["kind"]
    scope = {"site": request.site_context, "location": request.location_context}
    user, org = request.user, request.organization
    orders = kind in ORDERS
    inbox = kind == "unread_notifications"
    if not (settings.MAINTENANCE_API_ENABLED if orders else settings.ALERT_API_ENABLED) or (
        inbox and not settings.NOTIFICATION_API_ENABLED
    ):
        raise PermissionDenied
    if "filters" in widget:
        return authorized_operation_rows(
            request, widget["filters"], orders=orders, inbox=inbox, schemes=SCHEMES
        )
    if orders:
        return [read_work_order(user, org, source, **scope) for source in widget["sources"]]
    alerts = [
        get_numeric_alert(user, org, source, schemes=SCHEMES, **scope)
        for source in widget["sources"]
    ]
    if inbox and not all(
        feature_allows_device(
            user, org, alert.device, NOTIFICATION_FEATURE, "alerts.view_alertinstance"
        )
        for alert in alerts
    ):
        raise PermissionDenied
    return alerts


def _unread(request, sources):
    deliveries = (
        NotificationDelivery.objects.filter(
            delivery_ownership(),
            alert__in=sources,
            recipient_user=request.user,
            status="SENT",
            channel__channel_type="WEB",
            read_at__isnull=True,
        )
        .select_related(
            "alert__organization__tenant",
            "alert__device__site",
            "alert__device__location",
            "alert__rule",
            "channel",
            "recipient_user",
            "route__recipient_group",
        )
        .order_by("-sent_at", "-pk")
    )
    count = 0
    batch = list(deliveries[:INBOX_LIMIT])
    for delivery in batch:
        try:
            recipient_address(delivery)
        except PermissionDenied:
            continue
        count += 1
    return count, len(batch) < INBOX_LIMIT


def _counts(kind, sources):
    if kind == "alert_severity":
        return Counter(row.severity for row in sources if row.status != AlertStatus.RESOLVED)
    if kind == "work_order_status":
        return Counter(row.status for row in sources)
    if kind == "unacknowledged_alerts":
        return {"unacknowledged": sum(row.status == AlertStatus.OPEN for row in sources)}
    if kind == "critical_alerts":
        return {
            "critical": sum(
                row.status != AlertStatus.RESOLVED and row.severity == AlertSeverity.CRITICAL
                for row in sources
            )
        }
    if kind == "active_alerts":
        return {"active": sum(row.status != AlertStatus.RESOLVED for row in sources)}
    if kind == "open_work_orders":
        return {"open": sum(row.status == WorkOrderStatus.OPEN for row in sources)}
    now = timezone.now()
    return {"overdue": sum(row.status in ACTIVE and row.due_at < now for row in sources)}


def _group(rows, field):
    return {
        row[field]: row["total"]
        for row in rows.values(field).annotate(total=Count("pk")).order_by()
    }


def _aggregate(kind, rows):
    if kind == "work_order_status":
        return _group(rows.filter(status__in=WorkOrderStatus.values), "status")
    if kind == "open_work_orders":
        return {"open": rows.filter(status=WorkOrderStatus.OPEN).count()}
    if kind == "overdue_work_orders":
        return {"overdue": rows.filter(status__in=ACTIVE, due_at__lt=timezone.now()).count()}
    if kind == "unacknowledged_alerts":
        return {"unacknowledged": rows.filter(status=AlertStatus.OPEN).count()}
    active = rows.filter(status__in=(AlertStatus.OPEN, AlertStatus.ACKNOWLEDGED))
    if kind == "alert_severity":
        return _group(active.filter(severity__in=AlertSeverity.values), "severity")
    if kind == "critical_alerts":
        return {"critical": active.filter(severity=AlertSeverity.CRITICAL).count()}
    return {"active": active.count()}


def _alert_trend(alerts, filters):
    """Count TRIGGERED occurrences of authorized alerts per fixed bucket ending now."""
    end = timezone.now()
    bucket = timedelta(hours=filters["bucket_hours"])
    start = end - timedelta(hours=filters["lookback_hours"])
    occurrences = AlertOccurrence.objects.filter(
        alert__in=alerts.values("pk"),
        occurrence_type="TRIGGERED",
        occurred_at__gt=start,
        occurred_at__lte=end,
    ).values_list("occurred_at", flat=True)
    count = filters["lookback_hours"] // filters["bucket_hours"]
    totals = [0] * count
    for occurred_at in occurrences.iterator():
        totals[min(count - 1, int((occurred_at - start) // bucket))] += 1
    return {
        "kind": "alert_trend",
        "counts": {"triggered": sum(totals)},
        "buckets": [
            {"start": start + bucket * index, "end": start + bucket * (index + 1), "count": total}
            for index, total in enumerate(totals)
        ],
    }


def _recent_alerts(alerts):
    """Return the newest authorized alerts with an exact total and a truncation flag."""
    total = alerts.count()
    rows = alerts.select_related("device").order_by("-last_triggered_at", "-pk")[:RECENT_LIMIT]
    return {
        "kind": "recent_alerts",
        "counts": {"total": total},
        "truncated": total > RECENT_LIMIT,
        "items": [
            {
                "id": row.public_id,
                "device": row.device.public_id,
                "severity": row.severity,
                "status": row.status,
                "last_triggered_at": row.last_triggered_at,
            }
            for row in rows
        ],
    }


def visible_operations_dashboards(request):
    result = []
    for dashboard in _published(request.organization).get("operations_dashboards", []):
        widgets = []
        for widget in dashboard["widgets"]:
            try:
                _sources(request, widget)
            except (ObjectDoesNotExist, PermissionDenied):
                continue
            widgets.append(
                {key: value for key, value in widget.items() if key not in {"sources", "filters"}}
            )
        if widgets:
            result.append({**dashboard, "widgets": widgets})
    return result


def read_operations_widget(request, dashboard_code, widget_code):
    for dashboard in _published(request.organization).get("operations_dashboards", []):
        if dashboard["code"] != dashboard_code:
            continue
        for widget in dashboard["widgets"]:
            if widget["code"] == widget_code:
                kind = widget["kind"]
                sources = _sources(request, widget)
                if kind == "unread_notifications":
                    count, complete = _unread(request, sources)
                    return {"kind": kind, "counts": {"unread": count}, "complete": complete}
                if kind == "alert_trend":
                    return _alert_trend(sources, widget["filters"])
                if kind == "recent_alerts":
                    return _recent_alerts(sources)
                counts = (
                    _aggregate(kind, sources) if "filters" in widget else _counts(kind, sources)
                )
                return {"kind": kind, "counts": counts}
    raise PermissionDenied
