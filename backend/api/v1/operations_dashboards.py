from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from api.v1.widget_display import WidgetDisplay
from apps.workspace.operations_dashboards import (
    read_operations_widget,
    visible_operations_dashboards,
)
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response


class OperationsWidgetDefinition(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    kind = serializers.CharField()
    x = serializers.IntegerField()
    y = serializers.IntegerField()
    width = serializers.IntegerField()
    height = serializers.IntegerField()
    display = WidgetDisplay(required=False)


class OperationsDashboardDefinition(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    widgets = OperationsWidgetDefinition(many=True)


class OperationsDashboardsResult(serializers.Serializer):
    dashboards = OperationsDashboardDefinition(many=True)


class OperationsTrendBucket(serializers.Serializer):
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()
    count = serializers.IntegerField(min_value=0)


class OperationsRecentAlert(serializers.Serializer):
    id = serializers.UUIDField()
    device = serializers.UUIDField()
    severity = serializers.CharField()
    status = serializers.CharField()
    last_triggered_at = serializers.DateTimeField()


class OperationsWidgetResult(serializers.Serializer):
    kind = serializers.CharField()
    counts = serializers.DictField(child=serializers.IntegerField())
    complete = serializers.BooleanField(
        required=False, help_text="If false, counts are lower bounds from a bounded scan."
    )
    buckets = OperationsTrendBucket(
        many=True, required=False, help_text="Exact counts per bucket for alert_trend."
    )
    items = OperationsRecentAlert(
        many=True, required=False, help_text="Newest authorized alerts for recent_alerts."
    )
    truncated = serializers.BooleanField(
        required=False, help_text="True when more matching alerts exist than items returned."
    )


class OperationsDashboardsView(ReleaseControlledView):
    release_setting = "WORKSPACE_API_ENABLED"

    @extend_schema(responses=OperationsDashboardsResult)
    def get(self, request):
        resolve_organization_scope(request)
        return Response(
            OperationsDashboardsResult({"dashboards": visible_operations_dashboards(request)}).data
        )


class OperationsWidgetView(ReleaseControlledView):
    release_setting = "WORKSPACE_API_ENABLED"

    @extend_schema(responses=OperationsWidgetResult)
    def get(self, request, dashboard, widget):
        resolve_organization_scope(request)
        try:
            result = read_operations_widget(request, dashboard, widget)
        except (ObjectDoesNotExist, PermissionDenied) as exc:
            raise NotFound from exc
        return Response(OperationsWidgetResult(result).data)


urlpatterns = [
    path(
        "workspace/operations-dashboards/",
        OperationsDashboardsView.as_view(),
        name="operations-dashboards",
    ),
    path(
        "workspace/operations-dashboards/<str:dashboard>/widgets/<str:widget>/",
        OperationsWidgetView.as_view(),
        name="operations-widget",
    ),
]
