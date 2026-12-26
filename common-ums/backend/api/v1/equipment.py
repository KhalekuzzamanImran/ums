from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from apps.capabilities.effective import feature_allows_device
from apps.configuration.models import DeviceCollectionAssignment, EquipmentAsset
from apps.configuration.services.equipment import EQUIPMENT_FEATURE
from apps.devices.models import BacnetPoint
from apps.metrics.models import DeviceModelMetric
from django.core.exceptions import ValidationError
from django.db.models import F, Q
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response


class EquipmentEndpoint(serializers.Serializer):
    id = serializers.UUIDField(source="public_id")
    protocol = serializers.CharField()


class EquipmentMeasurement(serializers.Serializer):
    id = serializers.UUIDField(source="public_id")
    code = serializers.CharField(source="metric.code")
    semantic = serializers.CharField(source="metric.semantic")
    unit = serializers.CharField(source="metric.canonical_unit.code", allow_null=True)


class EquipmentBacnetPoint(serializers.Serializer):
    id = serializers.UUIDField(source="public_id")
    endpoint = serializers.UUIDField(source="controller.endpoint.public_id")
    measurement = serializers.UUIDField(source="metric.public_id")
    name = serializers.CharField()


class EquipmentDetail(serializers.Serializer):
    id = serializers.UUIDField(source="public_id")
    device = serializers.UUIDField(source="device.public_id")
    site = serializers.UUIDField(source="device.site.public_id")
    location = serializers.UUIDField(source="device.location.public_id", allow_null=True)
    system = serializers.UUIDField(source="system.public_id")
    system_name = serializers.CharField(source="system.name")
    utility = serializers.CharField(source="system.utility.code")
    template = serializers.UUIDField(source="template.public_id")
    equipment_kind = serializers.CharField(source="template.kind")
    collection_profile = serializers.UUIDField(allow_null=True)
    collection_active = serializers.BooleanField()
    endpoints = EquipmentEndpoint(many=True)
    endpoints_truncated = serializers.BooleanField()
    measurements = EquipmentMeasurement(many=True)
    measurements_truncated = serializers.BooleanField()
    bacnet_points = EquipmentBacnetPoint(many=True)
    bacnet_points_truncated = serializers.BooleanField()


def _equipment_scope(request, asset_id):
    organization, site = resolve_organization_scope(request)
    assets = EquipmentAsset.objects.filter(
        Q(system__location__isnull=True) | Q(system__location_id=F("device__location_id")),
        is_active=True,
        device__is_active=True,
        device__organization=organization,
        device__site__is_active=True,
        system__is_active=True,
        system__site_id=F("device__site_id"),
        system__utility__is_active=True,
        template__is_active=True,
        template__device_model_id=F("device__device_model_id"),
    ).select_related("device__site", "device__location", "system__utility", "template")
    if site:
        assets = assets.filter(device__site=site)
    if request.location_context:
        assets = assets.filter(device__location=request.location_context)
    asset = get_object_or_404(assets, public_id=asset_id)
    device = asset.device
    if not feature_allows_device(
        request.user,
        organization,
        device,
        EQUIPMENT_FEATURE,
        "configuration.view_equipmentasset",
    ):
        raise NotFound
    return organization, asset


class EquipmentDetailView(ReleaseControlledView):
    release_setting = "EQUIPMENT_API_ENABLED"

    @extend_schema(responses=EquipmentDetail)
    def get(self, request, asset_id):
        organization, asset = _equipment_scope(request, asset_id)
        device = asset.device
        assignment = (
            DeviceCollectionAssignment.objects.filter(
                Q(profile__organization=organization) | Q(profile__organization__isnull=True),
                device=device,
                profile__is_active=True,
            )
            .select_related("profile")
            .first()
        )
        endpoints = list(device.endpoints.filter(is_active=True).order_by("pk")[:101])
        measurements = list(
            DeviceModelMetric.objects.filter(
                device_model=device.device_model, is_active=True, metric__is_active=True
            )
            .select_related("metric__canonical_unit")
            .order_by("sort_order", "pk")[:101]
        )
        points = list(
            BacnetPoint.objects.filter(
                Q(location__isnull=True) | Q(location=device.location),
                controller__endpoint__device=device,
                controller__endpoint__protocol="BACNET_IP",
                controller__endpoint__is_active=True,
                is_active=True,
                metric__device_model=device.device_model,
                metric__is_active=True,
                metric__metric__is_active=True,
            )
            .select_related("controller__endpoint", "metric")
            .order_by("pk")[:101]
        )
        asset.collection_profile = assignment.profile.public_id if assignment else None
        asset.collection_active = assignment.is_active if assignment else False
        asset.endpoints = endpoints[:100]
        asset.endpoints_truncated = len(endpoints) > 100
        asset.measurements = measurements[:100]
        asset.measurements_truncated = len(measurements) > 100
        asset.bacnet_points = points[:100]
        asset.bacnet_points_truncated = len(points) > 100
        return Response(EquipmentDetail(asset).data)


class EquipmentRole(serializers.Serializer):
    role = serializers.CharField()
    device = serializers.UUIDField(source="device.public_id")
    measurement = serializers.UUIDField(source="measurement.public_id")
    unit = serializers.CharField(source="measurement.metric.canonical_unit.code", allow_null=True)


class EquipmentRolesView(ReleaseControlledView):
    release_setting = "EQUIPMENT_API_ENABLED"

    @extend_schema(responses=EquipmentRole(many=True))
    def get(self, request, asset_id):
        organization, asset = _equipment_scope(request, asset_id)
        allowed = []
        for binding in asset.role_bindings.select_related(
            "device__site", "device__location", "measurement__metric__canonical_unit"
        ).order_by("role")[:40]:
            if (
                request.location_context
                and binding.device.location_id != request.location_context.pk
            ):
                continue
            try:
                binding.validate_for(asset)
            except ValidationError:
                continue
            if feature_allows_device(
                request.user,
                organization,
                binding.device,
                EQUIPMENT_FEATURE,
                "configuration.view_equipmentasset",
            ):
                allowed.append(binding)
        return Response(EquipmentRole(allowed, many=True).data)
