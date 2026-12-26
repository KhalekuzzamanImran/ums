from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from api.v1.indicators import IndicatorHistoryQuery, IndicatorHistoryResult
from api.v1.utility_analytics import PeriodQuery
from api.v1.widget_display import WidgetDisplay
from apps.business.services.indicators import validate_period
from apps.workspace.indicator_dashboards import read_indicator_widget, visible_indicator_dashboards
from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response


class IndicatorWidgetDefinition(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    formula = serializers.UUIDField()
    unit = serializers.CharField()
    x = serializers.IntegerField()
    y = serializers.IntegerField()
    width = serializers.IntegerField()
    height = serializers.IntegerField()
    display = WidgetDisplay(required=False)


class IndicatorDashboardDefinition(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    widgets = IndicatorWidgetDefinition(many=True)


class IndicatorDashboardsResult(serializers.Serializer):
    dashboards = IndicatorDashboardDefinition(many=True)


class IndicatorDashboardsView(ReleaseControlledView):
    release_setting = "WORKSPACE_API_ENABLED"

    def initial(self, request, *args, **kwargs):
        if not settings.UTILITY_ANALYTICS_API_ENABLED:
            raise NotFound
        return super().initial(request, *args, **kwargs)

    @extend_schema(parameters=[PeriodQuery], responses=IndicatorDashboardsResult)
    def get(self, request):
        resolve_organization_scope(request)
        query = PeriodQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        try:
            validate_period(**query.validated_data)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        result = visible_indicator_dashboards(request, **query.validated_data)
        return Response(IndicatorDashboardsResult({"dashboards": result}).data)


class IndicatorDashboardWidgetView(IndicatorDashboardsView):
    @extend_schema(parameters=[IndicatorHistoryQuery], responses=IndicatorHistoryResult)
    def get(self, request, dashboard, widget):
        resolve_organization_scope(request)
        query = IndicatorHistoryQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        try:
            result = read_indicator_widget(request, dashboard, widget, **query.validated_data)
        except (ObjectDoesNotExist, PermissionDenied) as exc:
            raise NotFound from exc
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return Response(IndicatorHistoryResult(result).data)


urlpatterns = [
    path(
        "workspace/indicator-dashboards/",
        IndicatorDashboardsView.as_view(),
        name="indicator-dashboards",
    ),
    path(
        "workspace/indicator-dashboards/<str:dashboard>/widgets/<str:widget>/",
        IndicatorDashboardWidgetView.as_view(),
        name="indicator-dashboard-widget",
    ),
]
