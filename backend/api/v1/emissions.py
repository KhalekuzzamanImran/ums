from api.bounded_json import BoundedJSONParser
from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from api.v1.indicators import IndicatorHistoryQuery
from api.v1.utility_analytics import PeriodQuery
from apps.business.models import EmissionInventoryResult, EmissionInventoryRevision
from apps.business.services.emissions import (
    calculate_emission_inventory,
    emission_history,
    read_emission_result,
)
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.shortcuts import get_object_or_404
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response


class EmissionResult(serializers.Serializer):
    id = serializers.UUIDField(source="public_id")
    inventory = serializers.UUIDField(source="inventory.public_id")
    version = serializers.IntegerField(source="inventory.version")
    start = serializers.DateTimeField(source="period_start")
    end = serializers.DateTimeField(source="period_end")
    scope = serializers.CharField(source="evidence.scope")
    method = serializers.CharField(source="evidence.method")
    category = serializers.CharField(source="evidence.category")
    quantity = serializers.CharField(source="evidence.quantity", allow_null=True)
    unit = serializers.CharField(source="evidence.unit")
    evidence_status = serializers.CharField(source="evidence.status")
    activities = serializers.ListField(source="evidence.activities", child=serializers.DictField())
    production = serializers.DictField(source="evidence.production", allow_null=True)
    intensity = serializers.DictField(source="evidence.intensity", allow_null=True)
    target = serializers.DictField(source="evidence.target", allow_null=True)


class EmissionHistoryResult(serializers.Serializer):
    results = EmissionResult(many=True)
    truncated = serializers.BooleanField()


class EmissionInventoryView(ReleaseControlledView):
    release_setting = "ESG_API_ENABLED"
    parser_classes = (BoundedJSONParser,)

    @extend_schema(request=PeriodQuery, responses=EmissionResult)
    def post(self, request, inventory_id):
        organization, site = resolve_organization_scope(request)
        query = PeriodQuery(data=request.data)
        query.is_valid(raise_exception=True)
        try:
            result = calculate_emission_inventory(
                request.user,
                organization,
                inventory_id,
                site=site,
                location=request.location_context,
                **query.validated_data,
            )
        except (ObjectDoesNotExist, PermissionDenied) as exc:
            raise NotFound from exc
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return Response(EmissionResult(result).data)

    @extend_schema(parameters=[IndicatorHistoryQuery], responses=EmissionHistoryResult)
    def get(self, request, inventory_id):
        organization, site = resolve_organization_scope(request)
        revision = get_object_or_404(
            EmissionInventoryRevision, organization=organization, public_id=inventory_id
        )
        query = IndicatorHistoryQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        try:
            result = emission_history(
                request.user,
                organization,
                revision,
                site=site,
                location=request.location_context,
                **query.validated_data,
            )
        except PermissionDenied as exc:
            raise NotFound from exc
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return Response(EmissionHistoryResult(result).data)


class EmissionResultView(ReleaseControlledView):
    release_setting = "ESG_API_ENABLED"

    @extend_schema(responses=EmissionResult)
    def get(self, request, result_id):
        organization, site = resolve_organization_scope(request)
        result = get_object_or_404(
            EmissionInventoryResult.objects.select_related("inventory", "calculation_run"),
            public_id=result_id,
            inventory__organization=organization,
        )
        try:
            read_emission_result(
                request.user, organization, result, site=site, location=request.location_context
            )
        except PermissionDenied as exc:
            raise NotFound from exc
        return Response(EmissionResult(result).data)


urlpatterns = [
    path(
        "esg/inventories/<uuid:inventory_id>/results/",
        EmissionInventoryView.as_view(),
        name="emission-inventory-results",
    ),
    path("esg/results/<uuid:result_id>/", EmissionResultView.as_view(), name="emission-result"),
]
