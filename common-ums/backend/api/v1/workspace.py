"""Workspace navigation, choices, and dashboard routes."""

from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from api.v1.bms import TelemetryResult
from api.v1.utility_analytics import PeriodQuery, UtilityPeriodResult
from api.v1.widget_display import WidgetDisplay
from apps.organizations.models import Location, OrganizationUnit, Site
from apps.organizations.services.access import PermissionService, ResourceScope
from apps.workspace.services import navigation, visible_dashboards, widget_data
from django.core.exceptions import PermissionDenied as ModelPermissionDenied
from django.db.models import F, Q
from django.urls import path
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    OpenApiParameter,
    PolymorphicProxySerializer,
    extend_schema,
    extend_schema_field,
)
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response


@extend_schema_field(
    {"type": "array", "items": {"$ref": "#/components/schemas/WorkspaceNavigationItem"}}
)
class WorkspaceNavigationChildren(serializers.ListField):
    pass


class WorkspaceNavigationItem(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    icon = serializers.CharField()
    route = serializers.CharField(allow_null=True)
    children = WorkspaceNavigationChildren()


class WorkspaceNavigation(serializers.Serializer):
    items = WorkspaceNavigationItem(many=True)


class WorkspaceNavigationView(ReleaseControlledView):
    release_setting = "WORKSPACE_API_ENABLED"

    @extend_schema(responses=WorkspaceNavigation)
    def get(self, request):
        resolve_organization_scope(request)
        return Response({"items": navigation(request)})


class WorkspaceChoice(serializers.Serializer):
    public_id = serializers.UUIDField()
    name = serializers.CharField()


class WorkspaceChoiceList(serializers.Serializer):
    results = WorkspaceChoice(many=True)
    truncated = serializers.BooleanField()


class WorkspaceOptions(serializers.Serializer):
    units = WorkspaceChoiceList()
    sites = WorkspaceChoiceList()
    locations = WorkspaceChoiceList()


class WorkspaceOptionsView(ReleaseControlledView):
    release_setting = "WORKSPACE_API_ENABLED"

    @extend_schema(responses=WorkspaceOptions)
    def get(self, request):
        org, site = resolve_organization_scope(request)
        models = (
            ("units", OrganizationUnit, {"organization": org}, "units"),
            ("sites", Site, {"organization": org}, "sites"),
            ("locations", Location, {"site__organization": org, "site__is_active": True}, None),
        )
        result = {}
        for key, model, filters, scope_field in models:
            scope = ResourceScope.from_grants(
                PermissionService.grants(
                    request.user, org, f"organizations.view_{model._meta.model_name}", site=site
                ),
                org,
            )
            rows = model.objects.filter(is_active=True, **filters)
            if model is Location:
                rows = rows.filter(
                    Q(parent_location__isnull=True) | Q(parent_location__site_id=F("site_id"))
                )
                if site:
                    rows = rows.filter(site=site)
                if request.location_context:
                    rows = rows.filter(pk=request.location_context.pk)
                if not scope.organization_wide:
                    rows = rows.filter(scope.locations_filter("pk"))
            elif request.location_context or (site and model is OrganizationUnit):
                rows = rows.none()
            else:
                if site and model is Site:
                    rows = rows.filter(pk=site.pk)
                if not scope.organization_wide:
                    rows = rows.filter(pk__in=getattr(scope, scope_field))
            values = list(rows.order_by("name", "pk").values("public_id", "name")[:201])
            result[key] = {"results": values[:200], "truncated": len(values) > 200}
        return Response(result)


class WorkspaceWidgetDefinition(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    kind = serializers.CharField()
    device = serializers.UUIDField()
    metric = serializers.UUIDField()
    x = serializers.IntegerField(min_value=0)
    y = serializers.IntegerField(min_value=0)
    width = serializers.IntegerField(min_value=1, max_value=12)
    height = serializers.IntegerField(min_value=1, max_value=100)
    display = WidgetDisplay(required=False)


class WorkspaceDashboard(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    widgets = WorkspaceWidgetDefinition(many=True)


class WorkspaceDashboards(serializers.Serializer):
    dashboards = WorkspaceDashboard(many=True)


class WorkspaceDashboardsView(ReleaseControlledView):
    release_setting = "WORKSPACE_API_ENABLED"

    @extend_schema(responses=WorkspaceDashboards)
    def get(self, request):
        resolve_organization_scope(request)
        return Response(
            {
                "dashboards": [
                    {"code": code, "label": label, "widgets": [widget for widget, _ in widgets]}
                    for code, label, widgets in visible_dashboards(request)
                ]
            }
        )


class WorkspaceWidgetView(ReleaseControlledView):
    release_setting = "WORKSPACE_API_ENABLED"

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name=field, type=OpenApiTypes.DATETIME, description="For utility widgets."
            )
            for field in ("start", "end")
        ],
        responses=PolymorphicProxySerializer(
            component_name="WorkspaceWidgetData",
            serializers=[TelemetryResult, UtilityPeriodResult],
            resource_type_field_name=None,
        ),
    )
    def get(self, request, dashboard, widget):
        resolve_organization_scope(request)
        period = None
        if {"start", "end"} & request.query_params.keys():
            query = PeriodQuery(data=request.query_params)
            query.is_valid(raise_exception=True)
            period = query.validated_data
        try:
            return Response(widget_data(request, dashboard, widget, period=period))
        except ModelPermissionDenied as exc:
            raise NotFound from exc
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc


urlpatterns = [
    path("workspace/navigation/", WorkspaceNavigationView.as_view()),
    path("workspace/options/", WorkspaceOptionsView.as_view()),
    path("workspace/dashboards/", WorkspaceDashboardsView.as_view()),
    path(
        "workspace/dashboards/<str:dashboard>/widgets/<str:widget>/", WorkspaceWidgetView.as_view()
    ),
]
