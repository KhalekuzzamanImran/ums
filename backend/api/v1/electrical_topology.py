"""Configured electrical topology per site (UI-13), behind ELECTRICAL_TOPOLOGY_API_ENABLED."""

from api.organization_scope import header_uuid, resolve_organization_scope
from api.release import ReleaseControlledView
from apps.configuration.services.electrical_topology import configure_topology, read_topology
from apps.organizations.models import Site
from django.core.exceptions import PermissionDenied as ModelPermissionDenied
from django.urls import path
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

NO_STORE = {"Cache-Control": "private, no-store"}


class TopologySite(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()


class TopologyReading(serializers.Serializer):
    value = serializers.FloatField(allow_null=True)
    unit = serializers.CharField(allow_null=True)
    observed_at = serializers.DateTimeField(allow_null=True)
    status = serializers.ChoiceField(
        ["OK", "NOT_CONFIGURED", "NOT_AUTHORIZED", "NO_DATA", "NOT_GOOD_QUALITY"]
    )


class TopologyNode(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    kind = serializers.CharField()
    location = serializers.UUIDField(allow_null=True)
    device = serializers.UUIDField(allow_null=True)
    state = serializers.ChoiceField(["energized", "de_energized", "unknown"])
    state_status = serializers.ChoiceField(
        [
            "OK",
            "NOT_CONFIGURED",
            "NOT_AUTHORIZED",
            "NO_DATA",
            "NOT_GOOD_QUALITY",
            "UNMAPPED_VALUE",
        ]
    )
    state_observed_at = serializers.DateTimeField(allow_null=True)
    reading = TopologyReading()


class TopologyConnection(serializers.Serializer):
    id = serializers.UUIDField()
    upstream = serializers.UUIDField()
    downstream = serializers.UUIDField()


class Topology(serializers.Serializer):
    site = TopologySite()
    configured = serializers.BooleanField()
    nodes = TopologyNode(many=True)
    connections = TopologyConnection(many=True)


class TopologyNodeInput(serializers.Serializer):
    code = serializers.CharField(max_length=80)
    name = serializers.CharField(max_length=180)
    kind = serializers.CharField(max_length=30)
    location = serializers.UUIDField(required=False, allow_null=True)
    device = serializers.UUIDField(required=False, allow_null=True)
    power_metric = serializers.UUIDField(required=False, allow_null=True)
    state_metric = serializers.UUIDField(required=False, allow_null=True)
    energized_values = serializers.ListField(child=serializers.CharField(), required=False)
    de_energized_values = serializers.ListField(child=serializers.CharField(), required=False)
    order = serializers.IntegerField(required=False)


class TopologyConnectionInput(serializers.Serializer):
    upstream = serializers.CharField(max_length=80)
    downstream = serializers.CharField(max_length=80)


class TopologyDocument(serializers.Serializer):
    nodes = TopologyNodeInput(many=True)
    connections = TopologyConnectionInput(many=True)


class TopologyApplied(serializers.Serializer):
    nodes = serializers.IntegerField()
    connections = serializers.IntegerField()


def _site(request):
    _organization, site = resolve_organization_scope(request)
    if site is None or request.location_context is not None:
        raise ValidationError({"detail": "Electrical topology is read and configured per site."})
    return site


class ElectricalTopologyView(ReleaseControlledView):
    release_setting = "ELECTRICAL_TOPOLOGY_API_ENABLED"
    permission_classes = [IsAuthenticated]

    @extend_schema(responses=Topology)
    def get(self, request):
        site = _site(request)
        try:
            body = read_topology(request.user, request.organization, site)
        except ModelPermissionDenied as exc:
            raise PermissionDenied from exc
        return Response(Topology(body).data, headers=NO_STORE)

    @extend_schema(
        request=TopologyDocument, responses={200: TopologyApplied, 400: OpenApiTypes.OBJECT}
    )
    def put(self, request):
        # Configuration is platform-administered, like dashboard templates: the platform
        # administrator needs no tenant membership, so the site header alone names the site.
        if not (request.user.is_active and request.user.is_superuser):
            raise PermissionDenied
        site_id = header_uuid(request, "X-Site-ID", required=True)
        if not Site.objects.filter(public_id=site_id, is_active=True).exists():
            raise NotFound
        site = Site(public_id=site_id)
        try:
            result = configure_topology(site.public_id, request.data, actor=request.user)
        except ModelPermissionDenied as exc:
            raise PermissionDenied from exc
        except ValueError as exc:
            raise ValidationError({"detail": str(exc)}) from exc
        return Response(TopologyApplied(result).data)


urlpatterns = [
    path("electrical/topology/", ElectricalTopologyView.as_view(), name="electrical-topology")
]
