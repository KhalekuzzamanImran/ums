from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from api.v1.emissions import EmissionHistoryResult
from api.v1.utility_analytics import PeriodQuery
from api.v1.utility_rollups import UtilityRollupResult, UtilityRollupTrendResult
from api.v1.widget_display import WidgetDisplay
from apps.workspace.analytics_dashboards import read_analytics_widget, visible_analytics_dashboards
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.urls import path
from drf_spectacular.utils import PolymorphicProxySerializer, extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response


class AnalyticsWidgetDefinition(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    revision = serializers.UUIDField()
    kind = serializers.CharField()
    unit = serializers.CharField()
    x = serializers.IntegerField()
    y = serializers.IntegerField()
    width = serializers.IntegerField()
    height = serializers.IntegerField()
    display = WidgetDisplay(required=False)


class AnalyticsDashboardDefinition(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    widgets = AnalyticsWidgetDefinition(many=True)


class AnalyticsDashboardsResult(serializers.Serializer):
    dashboards = AnalyticsDashboardDefinition(many=True)


class AnalyticsWidgetQuery(PeriodQuery):
    bucket_hours = serializers.IntegerField(required=False, min_value=1, max_value=744)


class AnalyticsDashboardsView(ReleaseControlledView):
    release_setting = "WORKSPACE_API_ENABLED"

    @extend_schema(responses=AnalyticsDashboardsResult)
    def get(self, request):
        resolve_organization_scope(request)
        result = visible_analytics_dashboards(request)
        return Response(AnalyticsDashboardsResult({"dashboards": result}).data)


RESULTS = {
    "rollup_total": UtilityRollupResult,
    "site_comparison": UtilityRollupResult,
    "utility_distribution": UtilityRollupResult,
    "rollup_trend": UtilityRollupTrendResult,
    "emissions": EmissionHistoryResult,
}


class AnalyticsWidgetView(ReleaseControlledView):
    release_setting = "WORKSPACE_API_ENABLED"

    @extend_schema(
        parameters=[AnalyticsWidgetQuery],
        responses=PolymorphicProxySerializer(
            component_name="AnalyticsWidgetData",
            serializers=list(dict.fromkeys(RESULTS.values())),
            resource_type_field_name=None,
        ),
    )
    def get(self, request, dashboard, widget):
        resolve_organization_scope(request)
        query = AnalyticsWidgetQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        try:
            kind, data = read_analytics_widget(request, dashboard, widget, **query.validated_data)
        except (ObjectDoesNotExist, PermissionDenied) as exc:
            raise NotFound from exc
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return Response(RESULTS[kind](data).data)


urlpatterns = [
    path(
        "workspace/analytics-dashboards/",
        AnalyticsDashboardsView.as_view(),
        name="analytics-dashboards",
    ),
    path(
        "workspace/analytics-dashboards/<str:dashboard>/widgets/<str:widget>/",
        AnalyticsWidgetView.as_view(),
        name="analytics-widget",
    ),
]
