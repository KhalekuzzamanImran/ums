from api.bounded_json import BoundedJSONParser
from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from api.v1.utility_analytics import PeriodQuery
from apps.business.services.indicators import indicator_history, run_indicator, scoped_formula
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response


class IndicatorInputEvidence(serializers.Serializer):
    device = serializers.UUIDField()
    metric = serializers.UUIDField()
    site = serializers.UUIDField()
    location = serializers.UUIDField(allow_null=True)
    unit = serializers.CharField()
    operation = serializers.CharField()
    semantic = serializers.CharField()
    policy = serializers.DictField()
    quantity = serializers.CharField(allow_null=True)
    completeness = serializers.CharField()
    rollovers = serializers.IntegerField()


class IndicatorResult(serializers.Serializer):
    id = serializers.UUIDField(source="public_id")
    formula = serializers.UUIDField(source="formula.public_id")
    version = serializers.IntegerField(source="formula.version")
    start = serializers.DateTimeField(source="period_start")
    end = serializers.DateTimeField(source="period_end")
    value = serializers.DecimalField(max_digits=30, decimal_places=12, allow_null=True)
    quality = serializers.CharField()
    unit = serializers.CharField(source="input_snapshot.output_unit")
    run = serializers.UUIDField(source="input_snapshot.run")
    inputs = serializers.DictField(child=IndicatorInputEvidence(), source="input_snapshot.inputs")


class IndicatorHistoryQuery(PeriodQuery):
    limit = serializers.IntegerField(min_value=1, max_value=20, default=20)


class IndicatorHistoryResult(serializers.Serializer):
    results = IndicatorResult(many=True)
    truncated = serializers.BooleanField()


class IndicatorRunView(ReleaseControlledView):
    release_setting = "UTILITY_ANALYTICS_API_ENABLED"
    parser_classes = (BoundedJSONParser,)

    @extend_schema(request=PeriodQuery, responses=IndicatorResult)
    def post(self, request, formula_id):
        organization, site = resolve_organization_scope(request)
        query = PeriodQuery(data=request.data)
        query.is_valid(raise_exception=True)
        try:
            result = run_indicator(
                request.user,
                organization,
                formula_id,
                site=site,
                location=request.location_context,
                **query.validated_data,
            )
        except (ObjectDoesNotExist, PermissionDenied) as exc:
            raise NotFound from exc
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return Response(IndicatorResult(result).data)

    @extend_schema(parameters=[IndicatorHistoryQuery], responses=IndicatorHistoryResult)
    def get(self, request, formula_id):
        organization, site = resolve_organization_scope(request)
        query = IndicatorHistoryQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        try:
            formula = scoped_formula(organization, formula_id)
            result = indicator_history(
                request.user,
                organization,
                formula,
                site=site,
                location=request.location_context,
                **query.validated_data,
            )
        except (ObjectDoesNotExist, PermissionDenied) as exc:
            raise NotFound from exc
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return Response(IndicatorHistoryResult(result).data)


urlpatterns = [
    path(
        "analytics/calculations/<uuid:formula_id>/results/",
        IndicatorRunView.as_view(),
        name="indicator-results",
    ),
]
