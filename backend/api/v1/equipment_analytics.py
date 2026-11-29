from api.release import ReleaseControlledView
from api.v1.equipment import _equipment_scope
from api.v1.utility_analytics import PeriodQuery, UtilityPeriodResult
from apps.business.services.equipment_analytics import (
    ROLE_OPERATIONS,
    consumption_intensity,
    equipment_energy_efficiency,
    equipment_periods,
    equipment_runtime,
)
from django.conf import settings
from django.core.exceptions import PermissionDenied
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response


class EquipmentRoleQuery(PeriodQuery):
    role = serializers.CharField(max_length=64)


class EquipmentPeriodQuery(EquipmentRoleQuery):
    operation = serializers.ChoiceField(choices=tuple(ROLE_OPERATIONS))


class EquipmentIntensityQuery(PeriodQuery):
    consumption_role = serializers.CharField(max_length=64)
    production_role = serializers.CharField(max_length=64)

    def validate(self, attrs):
        if attrs["consumption_role"] == attrs["production_role"]:
            raise serializers.ValidationError("Use distinct consumption and production roles.")
        return attrs


class EquipmentIntensityResult(serializers.Serializer):
    consumption = UtilityPeriodResult()
    production = UtilityPeriodResult()
    quantity = serializers.CharField(allow_null=True)
    unit = serializers.CharField()
    completeness = serializers.CharField()


class EquipmentAnalyticsView(ReleaseControlledView):
    release_setting = "EQUIPMENT_API_ENABLED"

    def initial(self, request, *args, **kwargs):
        if not settings.UTILITY_ANALYTICS_API_ENABLED:
            raise NotFound
        super().initial(request, *args, **kwargs)

    def calculate(self, handler, request, asset_id, **values):
        organization, asset = _equipment_scope(request, asset_id)
        try:
            return handler(
                request.user,
                organization,
                asset,
                location=request.location_context,
                **values,
            )
        except PermissionDenied as exc:
            raise NotFound from exc
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc


class EquipmentPeriodView(EquipmentAnalyticsView):
    @extend_schema(parameters=[EquipmentPeriodQuery], responses=UtilityPeriodResult)
    def get(self, request, asset_id):
        query = EquipmentPeriodQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        values = dict(query.validated_data)
        role = values.pop("role")
        operation = values.pop("operation")
        periods = self.calculate(
            equipment_periods, request, asset_id, inputs={role: operation}, **values
        )
        return Response(UtilityPeriodResult(periods[role]).data)


class EquipmentIntensityView(EquipmentAnalyticsView):
    ratio = staticmethod(consumption_intensity)

    @extend_schema(parameters=[EquipmentIntensityQuery], responses=EquipmentIntensityResult)
    def get(self, request, asset_id):
        query = EquipmentIntensityQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        values = dict(query.validated_data)
        consumption_role = values.pop("consumption_role")
        production_role = values.pop("production_role")
        periods = self.calculate(
            equipment_periods,
            request,
            asset_id,
            inputs={consumption_role: "consumption", production_role: "production"},
            **values,
        )
        consumption, production = periods[consumption_role], periods[production_role]
        try:
            result = self.ratio(consumption, production)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return Response(
            EquipmentIntensityResult(
                {**result, "consumption": consumption, "production": production}
            ).data
        )


class EquipmentEfficiencyView(EquipmentIntensityView):
    ratio = staticmethod(equipment_energy_efficiency)


class EquipmentRuntimeResult(serializers.Serializer):
    device = serializers.UUIDField()
    metric = serializers.UUIDField()
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()
    runtime_seconds = serializers.CharField(allow_null=True)
    availability_percent = serializers.CharField(allow_null=True)
    completeness = serializers.CharField()


class EquipmentRuntimeView(EquipmentAnalyticsView):
    @extend_schema(parameters=[EquipmentRoleQuery], responses=EquipmentRuntimeResult)
    def get(self, request, asset_id):
        query = EquipmentRoleQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        result = self.calculate(equipment_runtime, request, asset_id, **query.validated_data)
        return Response(EquipmentRuntimeResult(result).data)
