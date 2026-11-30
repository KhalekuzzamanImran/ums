from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from api.v1.operational_inventory import EquipmentRoleReadiness
from api.v1.utility_analytics import AwareDateTime
from api.v1.widget_display import WidgetDisplay
from apps.workspace.equipment_analytics_dashboards import (
    WIDGET_KINDS,
    read_equipment_analytics_widget,
    visible_equipment_analytics_dashboards,
)
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response


class EquipmentAnalyticsWidgetDefinition(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    kind = serializers.ChoiceField(choices=WIDGET_KINDS)
    asset = serializers.UUIDField(required=False)
    assets = serializers.ListField(child=serializers.UUIDField(), required=False)
    role = serializers.CharField(required=False)
    consumption_role = serializers.CharField(required=False)
    production_role = serializers.CharField(required=False)
    max_age_seconds = serializers.IntegerField(required=False)
    unit = serializers.CharField(allow_null=True)
    x = serializers.IntegerField()
    y = serializers.IntegerField()
    width = serializers.IntegerField()
    height = serializers.IntegerField()
    display = WidgetDisplay(required=False)


class EquipmentAnalyticsDashboard(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    widgets = EquipmentAnalyticsWidgetDefinition(many=True)


class EquipmentAnalyticsDashboards(serializers.Serializer):
    dashboards = EquipmentAnalyticsDashboard(many=True)


class EquipmentAnalyticsWidgetQuery(serializers.Serializer):
    start = AwareDateTime(required=False)
    end = AwareDateTime(required=False)
    bucket_hours = serializers.IntegerField(
        required=False, min_value=1, max_value=744, help_text="Required for trend kinds."
    )

    def validate(self, attrs):
        if ("start" in attrs) != ("end" in attrs):
            raise serializers.ValidationError("Specify both start and end, or neither.")
        return attrs


class EquipmentAnalyticsSource(serializers.Serializer):
    role = serializers.CharField()
    device = serializers.UUIDField()
    metric = serializers.UUIDField()
    quantity = serializers.CharField(allow_null=True)
    unit = serializers.CharField(allow_null=True)
    completeness = serializers.CharField()
    quality = serializers.CharField(allow_null=True)
    observed_at = serializers.DateTimeField(allow_null=True)


class EquipmentAnalyticsBucket(serializers.Serializer):
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()
    value = serializers.CharField(allow_null=True)
    completeness = serializers.CharField()


class EquipmentAnalyticsComparison(serializers.Serializer):
    asset = serializers.UUIDField()
    value = serializers.CharField(allow_null=True)
    unit = serializers.CharField(allow_null=True)
    completeness = serializers.CharField()


class EquipmentAnalyticsWidgetData(serializers.Serializer):
    kind = serializers.ChoiceField(choices=WIDGET_KINDS)
    value = serializers.CharField(
        allow_null=True, help_text="Decimal result; null when unavailable or not applicable."
    )
    unit = serializers.CharField(allow_null=True)
    completeness = serializers.CharField(
        help_text=(
            "Calculation completeness, freshness status, or CONFIGURED/NOT_CONFIGURED "
            "for readiness. The value is exact only when this is COMPLETE or FRESH."
        )
    )
    start = serializers.DateTimeField(allow_null=True)
    end = serializers.DateTimeField(allow_null=True)
    evaluated_at = serializers.DateTimeField(allow_null=True)
    sources = EquipmentAnalyticsSource(many=True)
    roles = EquipmentRoleReadiness(many=True, allow_null=True)
    comparison = EquipmentAnalyticsComparison(
        many=True,
        allow_null=True,
        required=False,
        help_text="Comparison kinds only; one entry per compared asset.",
    )
    buckets = EquipmentAnalyticsBucket(
        many=True,
        allow_null=True,
        required=False,
        help_text="Trend kinds only; each bucket carries its own completeness.",
    )


class EquipmentAnalyticsDashboardsView(ReleaseControlledView):
    release_setting = "WORKSPACE_API_ENABLED"

    @extend_schema(responses=EquipmentAnalyticsDashboards)
    def get(self, request):
        resolve_organization_scope(request)
        result = visible_equipment_analytics_dashboards(request)
        return Response(EquipmentAnalyticsDashboards({"dashboards": result}).data)


class EquipmentAnalyticsWidgetView(ReleaseControlledView):
    release_setting = "WORKSPACE_API_ENABLED"

    @extend_schema(
        parameters=[EquipmentAnalyticsWidgetQuery], responses=EquipmentAnalyticsWidgetData
    )
    def get(self, request, dashboard, widget):
        resolve_organization_scope(request)
        query = EquipmentAnalyticsWidgetQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        try:
            data = read_equipment_analytics_widget(
                request,
                dashboard,
                widget,
                start=query.validated_data.get("start"),
                end=query.validated_data.get("end"),
                bucket_hours=query.validated_data.get("bucket_hours"),
            )
        except (ObjectDoesNotExist, PermissionDenied) as exc:
            raise NotFound from exc
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return Response(EquipmentAnalyticsWidgetData(data).data)


urlpatterns = [
    path(
        "workspace/equipment-analytics-dashboards/",
        EquipmentAnalyticsDashboardsView.as_view(),
        name="equipment-analytics-dashboards",
    ),
    path(
        "workspace/equipment-analytics-dashboards/<str:dashboard>/widgets/<str:widget>/",
        EquipmentAnalyticsWidgetView.as_view(),
        name="equipment-analytics-widget",
    ),
]
