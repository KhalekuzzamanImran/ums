from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from api.v1.utility_analytics import PeriodQuery
from apps.business.models import UtilityRollupRevision
from apps.business.services.utility_rollups import read_utility_rollup
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response


class UtilityRollupQuery(PeriodQuery):
    allow_partial = serializers.BooleanField(default=False, required=False)


class UtilityRollupTrendQuery(UtilityRollupQuery):
    bucket_hours = serializers.IntegerField(min_value=1, max_value=744)


class UtilityRollupSource(serializers.Serializer):
    device = serializers.UUIDField()
    metric = serializers.UUIDField()
    boundary = serializers.ListField(child=serializers.CharField())
    site = serializers.UUIDField()
    location = serializers.UUIDField(allow_null=True)
    source_unit = serializers.CharField()
    source_dimension = serializers.CharField()
    semantic = serializers.CharField()
    policy = serializers.DictField()
    factor = serializers.CharField()
    quantity = serializers.CharField(allow_null=True)
    completeness = serializers.CharField()
    converted_quantity = serializers.CharField(allow_null=True)
    share_percent = serializers.CharField(allow_null=True)
    rollovers = serializers.IntegerField()


class UtilityRollupSite(serializers.Serializer):
    site = serializers.UUIDField()
    quantity = serializers.CharField(allow_null=True)
    completeness = serializers.CharField()


class UtilityRollupPeriod(serializers.Serializer):
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()
    quantity = serializers.CharField(allow_null=True)
    completeness = serializers.CharField()
    sources = UtilityRollupSource(many=True)
    sites = UtilityRollupSite(many=True)


class UtilityRollupDefinition(serializers.Serializer):
    revision = serializers.UUIDField()
    version = serializers.IntegerField()
    utility = serializers.CharField()
    operation = serializers.CharField()
    unit = serializers.CharField()


class UtilityRollupResult(UtilityRollupDefinition, UtilityRollupPeriod):
    pass


class UtilityRollupTrendResult(UtilityRollupDefinition):
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()
    buckets = UtilityRollupPeriod(many=True)


class UtilityRollupView(ReleaseControlledView):
    release_setting = "UTILITY_ANALYTICS_API_ENABLED"

    @extend_schema(parameters=[UtilityRollupQuery], responses=UtilityRollupResult)
    def get(self, request, revision_id):
        return self.read(request, revision_id, UtilityRollupQuery, UtilityRollupResult)

    @staticmethod
    def read(request, revision_id, query_class, result_class):
        organization, site = resolve_organization_scope(request)
        revision = get_object_or_404(
            UtilityRollupRevision, organization=organization, public_id=revision_id
        )
        query = query_class(data=request.query_params)
        query.is_valid(raise_exception=True)
        try:
            result = read_utility_rollup(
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
        return Response(result_class(result).data)


class UtilityRollupTrendView(UtilityRollupView):
    @extend_schema(parameters=[UtilityRollupTrendQuery], responses=UtilityRollupTrendResult)
    def get(self, request, revision_id):
        return self.read(request, revision_id, UtilityRollupTrendQuery, UtilityRollupTrendResult)


urlpatterns = [
    path(
        "analytics/rollups/<uuid:revision_id>/", UtilityRollupView.as_view(), name="utility-rollup"
    ),
    path(
        "analytics/rollups/<uuid:revision_id>/trend/",
        UtilityRollupTrendView.as_view(),
        name="utility-rollup-trend",
    ),
]
