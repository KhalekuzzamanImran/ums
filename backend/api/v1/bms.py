"""Versioned collector and BMS telemetry routes."""

from datetime import timedelta

from api.bounded_json import BoundedJSONParser
from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from apps.devices.models import Device
from apps.edge import services
from apps.telemetry.models import QualityCode
from apps.telemetry.services.bms_read import read_bms
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.urls import path
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.exceptions import APIException, NotFound, PermissionDenied
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle, SimpleRateThrottle


class EdgeConflict(APIException):
    status_code = 409
    default_code = "edge_conflict"


class RevisionInput(serializers.Serializer):
    revision = serializers.IntegerField(min_value=1)


@extend_schema_field({"oneOf": [{"type": "number"}, {"type": "string"}]})
class ObservationValue(serializers.Field):
    pass


class EdgeObservationContract(serializers.Serializer):
    point_id = serializers.UUIDField()
    observed_at = serializers.DateTimeField()
    quality = serializers.ChoiceField(choices=QualityCode.values)
    value = ObservationValue()


@extend_schema_field(EdgeObservationContract)
class EdgeObservationPayload(serializers.DictField):
    """Keep the raw observation for revision-aware validation and receipt hashing."""


class BatchInput(RevisionInput):
    batch_id = serializers.UUIDField()
    observations = serializers.ListField(
        child=EdgeObservationPayload(), min_length=1, max_length=500
    )


class CollectorThrottle(AnonRateThrottle):
    """Keep the anonymous abuse limit and give verified collectors distinct budgets."""

    def allow_request(self, request, view):
        if self.rate is None:
            return True
        # Reject saturated anonymous sources before performing a credential lookup.
        self.now = self.timer()
        self.history = list(self.cache.get(self.get_cache_key(request, view), []))
        while self.history and self.history[-1] <= self.now - self.duration:
            self.history.pop()
        if len(self.history) >= self.num_requests:
            return False
        try:
            collector_id = services.verified_collector_id(
                view.kwargs["collector_id"], view.credential(request)
            )
        except (DjangoPermissionDenied, PermissionDenied):
            return super().allow_request(request, view)
        self.collector_id = collector_id
        return SimpleRateThrottle.allow_request(self, request, view)

    def get_cache_key(self, request, view):
        if collector_id := getattr(self, "collector_id", None):
            return self.cache_format % {"scope": "edge_collector", "ident": str(collector_id)}
        return super().get_cache_key(request, view)


class CollectorView(ReleaseControlledView):
    release_setting = "EDGE_API_ENABLED"
    authentication_classes = ()
    permission_classes = (AllowAny,)
    parser_classes = (BoundedJSONParser,)
    throttle_classes = (CollectorThrottle,)

    def credential(self, request):
        if not request.is_secure():
            raise PermissionDenied("Collector HTTPS is required.")
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        if scheme != "Edge":
            raise PermissionDenied("Edge credentials required.")
        return token

    def invoke(self, action, request, collector_id, *args, **kwargs):
        try:
            return action(collector_id, self.credential(request), *args, **kwargs)
        except DjangoPermissionDenied as exc:
            raise PermissionDenied(str(exc)) from exc
        except ValueError as exc:
            raise EdgeConflict(str(exc)) from exc


EDGE_HEADER = OpenApiParameter(
    "Authorization",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="Collector credential in the form Edge <token>. HTTPS required.",
)


class BatchReceipt(serializers.Serializer):
    batch_id = serializers.UUIDField()
    accepted = serializers.IntegerField()
    inserted = serializers.IntegerField()
    duplicates = serializers.IntegerField()
    rejected = serializers.IntegerField()


class EdgeOwnershipContract(serializers.Serializer):
    tenant = serializers.UUIDField()
    organization = serializers.UUIDField()
    site = serializers.UUIDField()
    device = serializers.UUIDField()
    location = serializers.UUIDField(allow_null=True)


class EdgePointContract(serializers.Serializer):
    id = serializers.UUIDField()
    metric_id = serializers.IntegerField()
    object_type = serializers.IntegerField()
    object_instance = serializers.IntegerField()
    property_identifier = serializers.IntegerField()
    name = serializers.CharField()
    kind = serializers.ChoiceField(choices=("NUMERIC", "STATE"))
    scale = serializers.CharField()
    offset = serializers.CharField()


class EdgeConfigurationContract(serializers.Serializer):
    revision = serializers.IntegerField()
    version = serializers.IntegerField()
    controller_id = serializers.UUIDField()
    device_location_id = serializers.IntegerField(allow_null=True)
    ownership = EdgeOwnershipContract(required=False)
    assignment_id = serializers.UUIDField(required=False)
    host = serializers.CharField()
    port = serializers.IntegerField()
    instance = serializers.IntegerField()
    network = serializers.IntegerField()
    timeout_ms = serializers.IntegerField()
    interval_seconds = serializers.IntegerField()
    retries = serializers.IntegerField()
    bulk_read = serializers.BooleanField()
    read_only = serializers.BooleanField()
    points = EdgePointContract(many=True)


class EdgeConfigurationView(CollectorView):
    @extend_schema(parameters=[EDGE_HEADER], responses=EdgeConfigurationContract)
    def get(self, request, collector_id):
        return Response(self.invoke(services.configuration, request, collector_id))


class EdgeAcknowledgeView(CollectorView):
    @extend_schema(parameters=[EDGE_HEADER], request=RevisionInput, responses={204: None})
    def post(self, request, collector_id):
        data = RevisionInput(data=request.data)
        data.is_valid(raise_exception=True)
        self.invoke(services.acknowledge, request, collector_id, data.validated_data["revision"])
        return Response(status=204)


class EdgeHeartbeatView(CollectorView):
    @extend_schema(parameters=[EDGE_HEADER], request=None, responses={204: None})
    def post(self, request, collector_id):
        self.invoke(services.heartbeat, request, collector_id)
        return Response(status=204)


class EdgeBatchView(CollectorView):
    @extend_schema(parameters=[EDGE_HEADER], request=BatchInput, responses=BatchReceipt)
    def post(self, request, collector_id):
        data = BatchInput(data=request.data)
        data.is_valid(raise_exception=True)
        values = data.validated_data
        return Response(
            self.invoke(
                services.ingest_batch,
                request,
                collector_id,
                batch_id=values["batch_id"],
                number=values["revision"],
                rows=values["observations"],
            )
        )


class TelemetryInput(serializers.Serializer):
    metric = serializers.UUIDField(required=False)
    start = serializers.DateTimeField(required=False)
    end = serializers.DateTimeField(required=False)
    limit = serializers.IntegerField(min_value=1, max_value=500, default=100)


@extend_schema_field({"oneOf": [{"type": "number"}, {"type": "string"}]})
class TelemetryValue(serializers.ReadOnlyField):
    pass


class TelemetryReading(serializers.Serializer):
    metric = serializers.UUIDField()
    value = TelemetryValue()
    observed_at = serializers.DateTimeField()
    quality = serializers.ChoiceField(choices=QualityCode.values)
    unit = serializers.CharField(allow_null=True)
    age_seconds = serializers.IntegerField(min_value=0)


class TelemetryResult(serializers.Serializer):
    results = TelemetryReading(many=True)
    truncated = serializers.BooleanField()


class DeviceTelemetryView(ReleaseControlledView):
    release_setting = "BMS_TELEMETRY_API_ENABLED"
    permission_classes = (IsAuthenticated,)

    @extend_schema(parameters=[TelemetryInput], responses=TelemetryResult)
    def get(self, request, device_id, series):
        if series not in {"latest", "history"}:
            raise NotFound
        organization, site = resolve_organization_scope(request)
        devices = Device.objects.filter(
            public_id=device_id, organization=organization, is_active=True
        )
        if site:
            devices = devices.filter(site=site)
        if request.location_context:
            devices = devices.filter(location=request.location_context)
        device = devices.select_related("site", "location").first()
        if device is None:
            raise NotFound
        data = TelemetryInput(data=request.query_params)
        data.is_valid(raise_exception=True)
        values = data.validated_data
        start, end = values.get("start"), values.get("end")
        if series == "history" and (
            "metric" not in values
            or not start
            or not end
            or not timedelta(0) < end - start <= timedelta(days=31)
        ):
            raise serializers.ValidationError(
                "History needs a metric and a range of at most 31 days."
            )
        try:
            result = read_bms(
                request.user,
                organization,
                device,
                series=series,
                metric_id=values.get("metric"),
                start=start,
                end=end,
                limit=values["limit"],
            )
        except DjangoPermissionDenied as exc:
            raise NotFound from exc
        return Response(result)


urlpatterns = [
    path("edge/v1/<uuid:collector_id>/configuration/", EdgeConfigurationView.as_view()),
    path("edge/v1/<uuid:collector_id>/acknowledgment/", EdgeAcknowledgeView.as_view()),
    path("edge/v1/<uuid:collector_id>/heartbeat/", EdgeHeartbeatView.as_view()),
    path("edge/v1/<uuid:collector_id>/batches/", EdgeBatchView.as_view()),
    path("bms/devices/<uuid:device_id>/<str:series>/", DeviceTelemetryView.as_view()),
]
