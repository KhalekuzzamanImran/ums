from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from apps.business.services.utility_analytics import (
    UTILITY_CONSUMPTION,
    UTILITY_INTERVAL_DEMAND,
    UTILITY_PEAK_DEMAND,
    UTILITY_PRODUCTION,
    scoped_utility_period,
)
from apps.devices.models import Device
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response


class AwareDateTime(serializers.DateTimeField):
    def enforce_timezone(self, value):
        if timezone.is_naive(value):
            raise serializers.ValidationError("Include an explicit time zone offset.")
        return super().enforce_timezone(value)


class PeriodQuery(serializers.Serializer):
    start = AwareDateTime()
    end = AwareDateTime()


class UtilityMeasurementQuery(PeriodQuery):
    metric = serializers.UUIDField()


class UtilityPeriodResult(serializers.Serializer):
    device = serializers.UUIDField()
    metric = serializers.UUIDField()
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()
    quantity = serializers.CharField(
        allow_null=True, help_text="Decimal amount in the returned unit."
    )
    unit = serializers.CharField()
    completeness = serializers.CharField()
    rollovers = serializers.IntegerField(min_value=0)


class UtilityPeriodView(ReleaseControlledView):
    release_setting = "UTILITY_ANALYTICS_API_ENABLED"
    feature = UTILITY_CONSUMPTION

    @extend_schema(parameters=[UtilityMeasurementQuery], responses=UtilityPeriodResult)
    def get(self, request, device_id):
        organization, site = resolve_organization_scope(request)
        devices = Device.objects.filter(
            organization=organization, is_active=True, site__is_active=True
        )
        if site:
            devices = devices.filter(site=site)
        if request.location_context:
            devices = devices.filter(location=request.location_context)
        device = get_object_or_404(devices.select_related("site", "location"), public_id=device_id)
        query = UtilityMeasurementQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        metric = query.validated_data["metric"]
        start, end = query.validated_data["start"], query.validated_data["end"]
        try:
            result = scoped_utility_period(
                request.user,
                organization,
                device,
                metric,
                feature=self.feature,
                start=start,
                end=end,
            )
        except PermissionDenied as exc:
            raise NotFound from exc
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return Response(UtilityPeriodResult(result).data)


class UtilityPeakDemandView(UtilityPeriodView):
    feature = UTILITY_PEAK_DEMAND


class UtilityIntervalDemandView(UtilityPeriodView):
    feature = UTILITY_INTERVAL_DEMAND


class UtilityProductionView(UtilityPeriodView):
    feature = UTILITY_PRODUCTION
