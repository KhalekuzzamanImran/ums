"""Organization-wide alarm and work-order feeds (UI-07, additive).

The frozen v1 lists alerts per device and work orders per asset. Operations
screens need one bounded, newest-first list across every device the caller may
read. Rows come from the same authorization used by operational dashboard
widgets (`authorized_operation_rows`): current tenant membership, effective
capability, action grants narrowed to granted sites/locations, the request's
site/location context and exact persisted provenance.
"""

from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from api.v1.numeric_alerts import NumericAlertResult
from api.v1.work_orders import WorkOrderSummary
from apps.alerts.models import AlertSeverity, AlertStatus
from apps.maintenance.models import WorkOrderStatus
from apps.workspace.operation_queries import authorized_operation_rows, validate_query
from apps.workspace.operations_dashboards import SCHEMES
from django.conf import settings
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response

FEED_LIMIT = 100
DEFAULT_LOOKBACK_HOURS = 168


class _FeedQuery(serializers.Serializer):
    lookback_hours = serializers.IntegerField(
        min_value=1, max_value=744, default=DEFAULT_LOOKBACK_HOURS
    )
    site = serializers.UUIDField(required=False)
    location = serializers.UUIDField(required=False)


class AlertFeedQuery(_FeedQuery):
    status = serializers.ChoiceField(choices=AlertStatus.values, required=False)
    severity = serializers.ChoiceField(choices=AlertSeverity.values, required=False)
    acknowledgment = serializers.ChoiceField(
        choices=("acknowledged", "unacknowledged"), required=False
    )
    active_only = serializers.BooleanField(required=False, default=False)


class WorkOrderFeedQuery(_FeedQuery):
    status = serializers.ChoiceField(choices=WorkOrderStatus.values, required=False)
    due = serializers.ChoiceField(choices=("overdue", "upcoming"), required=False)


class AlertFeedResult(serializers.Serializer):
    results = NumericAlertResult(many=True)
    total = serializers.IntegerField(min_value=0)
    truncated = serializers.BooleanField()


class WorkOrderFeedResult(serializers.Serializer):
    results = WorkOrderSummary(many=True)
    total = serializers.IntegerField(min_value=0)
    truncated = serializers.BooleanField()


def _filters(request, query_class):
    query = query_class(data=request.query_params)
    query.is_valid(raise_exception=True)
    data = dict(query.validated_data)
    active_only = data.pop("active_only", False)
    filters = {
        key: str(value) if key in {"site", "location"} else value for key, value in data.items()
    }
    try:
        validate_query(
            request.organization, filters, orders=query_class is WorkOrderFeedQuery, inbox=False
        )
    except ValueError as exc:
        raise ValidationError({"detail": str(exc)}) from exc
    return filters, active_only


def _page(rows, ordering):
    total = rows.count()
    return list(rows.order_by(*ordering)[:FEED_LIMIT]), total


class _FeedView(ReleaseControlledView):
    release_setting = "OPERATIONS_FEED_API_ENABLED"
    domain_setting = ""

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not getattr(settings, self.domain_setting, False):
            raise NotFound
        resolve_organization_scope(request)


class AlertFeedView(_FeedView):
    domain_setting = "ALERT_API_ENABLED"

    @extend_schema(
        operation_id="operational_alert_feed",
        parameters=[AlertFeedQuery],
        responses=AlertFeedResult,
    )
    def get(self, request):
        filters, active_only = _filters(request, AlertFeedQuery)
        rows = authorized_operation_rows(
            request, filters, orders=False, inbox=False, schemes=SCHEMES
        )
        if active_only:
            rows = rows.filter(status__in=(AlertStatus.OPEN, AlertStatus.ACKNOWLEDGED))
        results, total = _page(
            rows.select_related("rule", "device", "site"), ("-last_triggered_at", "-pk")
        )
        return Response(
            AlertFeedResult(
                {"results": results, "total": total, "truncated": total > FEED_LIMIT}
            ).data,
            headers={"Cache-Control": "no-store"},
        )


class WorkOrderFeedView(_FeedView):
    domain_setting = "MAINTENANCE_API_ENABLED"

    @extend_schema(
        operation_id="work_order_feed",
        parameters=[WorkOrderFeedQuery],
        responses=WorkOrderFeedResult,
    )
    def get(self, request):
        filters, _ = _filters(request, WorkOrderFeedQuery)
        rows = authorized_operation_rows(
            request, filters, orders=True, inbox=False, schemes=SCHEMES
        )
        results, total = _page(rows.select_related("asset", "plan", "assignee"), ("due_at", "-pk"))
        return Response(
            WorkOrderFeedResult(
                {"results": results, "total": total, "truncated": total > FEED_LIMIT}
            ).data,
            headers={"Cache-Control": "no-store"},
        )


urlpatterns = [
    path("alerts/feed/", AlertFeedView.as_view(), name="alert-feed"),
    path("maintenance/work-orders/feed/", WorkOrderFeedView.as_view(), name="work-order-feed"),
]
