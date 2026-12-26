from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from api.v1.equipment import _equipment_scope
from apps.configuration.services.equipment_readiness import equipment_readiness
from apps.devices.models import Device
from apps.telemetry.services.freshness import FRESHNESS_STATUSES, measurement_freshness
from django.core.exceptions import PermissionDenied
from django.db.models import F, Q
from django.shortcuts import get_object_or_404
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response


class EquipmentRoleReadiness(serializers.Serializer):
    role = serializers.CharField()
    required = serializers.BooleanField()
    state = serializers.ChoiceField(
        choices=(
            "UNBOUND",
            "INVALID_BINDING",
            "INVALID_PROFILE",
            "EDGE_ACKNOWLEDGED",
            "EDGE_UNACKNOWLEDGED",
            "POLLING_CONFIGURED",
            "POLLING_NOT_READY",
            "COMMISSIONING_PUBLISHED",
            "COLLECTION_UNCONFIGURED",
        )
    )


class EquipmentReadinessResult(serializers.Serializer):
    asset = serializers.UUIDField()
    configured = serializers.BooleanField()
    roles = EquipmentRoleReadiness(many=True)


class EquipmentReadinessView(ReleaseControlledView):
    release_setting = "EQUIPMENT_API_ENABLED"

    @extend_schema(responses=EquipmentReadinessResult)
    def get(self, request, asset_id):
        organization, asset = _equipment_scope(request, asset_id)
        try:
            result = equipment_readiness(
                request.user, organization, asset, location=request.location_context
            )
        except PermissionDenied as exc:
            raise NotFound from exc
        return Response(EquipmentReadinessResult(result).data)


class MeasurementFreshnessQuery(serializers.Serializer):
    max_age_seconds = serializers.IntegerField(min_value=1, max_value=604800)


class MeasurementFreshnessResult(serializers.Serializer):
    device = serializers.UUIDField()
    metric = serializers.UUIDField()
    status = serializers.ChoiceField(choices=FRESHNESS_STATUSES)
    age_seconds = serializers.IntegerField(allow_null=True)
    quality = serializers.CharField(allow_null=True)
    source_protocol = serializers.CharField(allow_null=True)
    observed_at = serializers.DateTimeField(allow_null=True)
    evaluated_at = serializers.DateTimeField()


class MeasurementFreshnessView(ReleaseControlledView):
    release_setting = "BMS_TELEMETRY_API_ENABLED"

    @extend_schema(parameters=[MeasurementFreshnessQuery], responses=MeasurementFreshnessResult)
    def get(self, request, device_id, metric_id):
        organization, site = resolve_organization_scope(request)
        devices = Device.objects.filter(
            Q(location__isnull=True) | Q(location__is_active=True, location__site_id=F("site_id")),
            organization=organization,
            site__organization=organization,
            is_active=True,
            site__is_active=True,
        ).select_related("site", "location")
        if site:
            devices = devices.filter(site=site)
        if request.location_context:
            devices = devices.filter(location=request.location_context)
        device = get_object_or_404(devices, public_id=device_id)
        query = MeasurementFreshnessQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        try:
            result = measurement_freshness(
                request.user, organization, device, metric_id, **query.validated_data
            )
        except PermissionDenied as exc:
            raise NotFound from exc
        return Response(MeasurementFreshnessResult(result).data)


urlpatterns = [
    path(
        "equipment/assets/<uuid:asset_id>/readiness/",
        EquipmentReadinessView.as_view(),
        name="equipment-readiness",
    ),
    path(
        "telemetry/devices/<uuid:device_id>/metrics/<uuid:metric_id>/freshness/",
        MeasurementFreshnessView.as_view(),
        name="measurement-freshness",
    ),
]
