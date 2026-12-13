"""Versioned collector and BMS telemetry routes."""

from datetime import timedelta

from api.bounded_json import BoundedJSONParser
from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from apps.devices.models import Device
from apps.edge import admission, services
from apps.telemetry.models import QualityCode
from apps.telemetry.services.bms_read import read_bms
from django.conf import settings
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.db import OperationalError, connection, transaction
from django.urls import path
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from redis.exceptions import RedisError
from rest_framework import serializers
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, Throttled
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle, SimpleRateThrottle


class EdgeConflict(APIException):
    status_code = 409
    default_code = "edge_conflict"


class EdgeAdmissionUnavailable(Throttled):
    status_code = 503
    default_detail = "Ingestion admission is temporarily unavailable."
    default_code = "edge_admission_unavailable"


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
            scope = services.verified_collector_scope(
                view.kwargs["collector_id"], view.credential(request)
            )
        except (DjangoPermissionDenied, PermissionDenied):
            return super().allow_request(request, view)
        if view.shared_ingestion_admission:
            view.verified_scope = scope
            return True
        self.collector_id = scope[1]
        return SimpleRateThrottle.allow_request(self, request, view)

    def get_cache_key(self, request, view):
        if collector_id := getattr(self, "collector_id", None):
            return self.cache_format % {"scope": "edge_collector", "ident": str(collector_id)}
        return super().get_cache_key(request, view)


class CollectorView(ReleaseControlledView):
    shared_ingestion_admission = False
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


class AssignmentConfigurationContract(EdgeConfigurationContract):
    checksum = serializers.CharField()


class AssignmentAcknowledgment(RevisionInput):
    checksum = serializers.RegexField(r"^[0-9a-f]{64}$")


class AssignmentGroup(RevisionInput):
    assignment_id = serializers.UUIDField()
    observations = serializers.ListField(
        child=EdgeObservationPayload(), min_length=1, max_length=500
    )


class AssignmentBatch(serializers.Serializer):
    batch_id = serializers.UUIDField()
    groups = AssignmentGroup(many=True, allow_empty=False, max_length=500)

    def validate_groups(self, groups):
        if sum(len(group["observations"]) for group in groups) > 500:
            raise serializers.ValidationError("A batch accepts at most 500 observations.")
        return groups


class MultiControllerView(CollectorView):
    def initial(self, request, *args, **kwargs):
        if not settings.EDGE_MULTI_CONTROLLER_ENABLED:
            raise NotFound
        super().initial(request, *args, **kwargs)


class AssignmentConfigurationView(MultiControllerView):
    @extend_schema(parameters=[EDGE_HEADER], responses=AssignmentConfigurationContract)
    def get(self, request, collector_id, assignment_id):
        return Response(
            self.invoke(services.assignment_configuration, request, collector_id, assignment_id)
        )


EDGE_ASSIGNMENT_PROTOCOLS = (
    "MODBUS_TCP",
    "MODBUS_RTU",
    "MODBUS_RTU_TCP",
    "SNMP",
    "SNMP_TRAP",
    "MQTT",
)


class ProtocolPointContract(serializers.Serializer):
    id = serializers.UUIDField()
    metric_id = serializers.IntegerField()
    measurement = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=("NUMERIC", "STATE"))
    unit = serializers.CharField(allow_null=True)
    scale = serializers.CharField()
    offset = serializers.CharField()
    function_code = serializers.IntegerField(required=False)
    address = serializers.IntegerField(required=False)
    register_count = serializers.IntegerField(required=False)
    data_type = serializers.CharField(required=False)
    byte_order = serializers.CharField(required=False)
    word_order = serializers.CharField(required=False)
    oid = serializers.CharField(required=False)
    state_map = serializers.DictField(required=False)
    topic_filter = serializers.CharField(required=False)
    payload_type = serializers.CharField(required=False)
    value_path = serializers.CharField(required=False, allow_blank=True)
    timestamp_path = serializers.CharField(required=False, allow_blank=True)
    quality_path = serializers.CharField(required=False, allow_blank=True)


class ProtocolAssignmentContract(serializers.Serializer):
    revision = serializers.IntegerField()
    version = serializers.IntegerField()
    protocol = serializers.ChoiceField(choices=EDGE_ASSIGNMENT_PROTOCOLS)
    endpoint_id = serializers.UUIDField()
    device_location_id = serializers.IntegerField(allow_null=True)
    ownership = EdgeOwnershipContract()
    assignment_id = serializers.UUIDField()
    commissioning_revision = serializers.IntegerField()
    commissioning_checksum = serializers.CharField()
    address = serializers.CharField()
    port = serializers.IntegerField(allow_null=True)
    options = serializers.DictField()
    collection = serializers.DictField(allow_null=True)
    gateway = serializers.UUIDField(required=False)
    max_concurrency = serializers.IntegerField(required=False)
    framing = serializers.CharField(required=False)
    credential_ref = serializers.UUIDField(allow_null=True)
    read_only = serializers.BooleanField()
    points = ProtocolPointContract(many=True)
    checksum = serializers.CharField()


class ProtocolAssignmentView(MultiControllerView):
    def initial(self, request, *args, **kwargs):
        if not settings.EDGE_PROTOCOL_ASSIGNMENTS_ENABLED:
            raise NotFound
        super().initial(request, *args, **kwargs)

    @extend_schema(parameters=[EDGE_HEADER], responses=ProtocolAssignmentContract)
    def get(self, request, collector_id, assignment_id):
        return Response(
            self.invoke(
                services.assignment_configuration,
                request,
                collector_id,
                assignment_id,
                protocol_route=True,
            )
        )


class EdgeTrapEvent(serializers.Serializer):
    event_id = serializers.UUIDField()
    source_ip = serializers.IPAddressField()
    source_port = serializers.IntegerField(min_value=1, max_value=65535)
    enterprise_oid = serializers.CharField(max_length=255)
    notification_oid = serializers.CharField(max_length=255)
    varbinds = serializers.DictField(child=serializers.JSONField())
    observed_at = serializers.DateTimeField(required=False)


class EdgeEventBatch(RevisionInput):
    events = EdgeTrapEvent(many=True, allow_empty=False, max_length=100)


class EdgeEventReceipt(serializers.Serializer):
    accepted = serializers.IntegerField()
    events = serializers.ListField(child=serializers.UUIDField())


class AssignmentEventsView(ProtocolAssignmentView):
    http_method_names = ["post"]

    @extend_schema(parameters=[EDGE_HEADER], request=EdgeEventBatch, responses=EdgeEventReceipt)
    def post(self, request, collector_id, assignment_id):
        data = EdgeEventBatch(data=request.data)
        data.is_valid(raise_exception=True)
        values = data.validated_data
        return Response(
            self.invoke(
                services.ingest_assignment_events,
                request,
                collector_id,
                assignment_id,
                number=values["revision"],
                events=values["events"],
            )
        )


class AssignmentAcknowledgmentView(MultiControllerView):
    @extend_schema(
        parameters=[EDGE_HEADER], request=AssignmentAcknowledgment, responses={204: None}
    )
    def post(self, request, collector_id, assignment_id):
        data = AssignmentAcknowledgment(data=request.data)
        data.is_valid(raise_exception=True)
        self.invoke(
            services.acknowledge,
            request,
            collector_id,
            data.validated_data["revision"],
            assignment_id=assignment_id,
            checksum=data.validated_data["checksum"],
        )
        return Response(status=204)


class AssignmentBatchView(MultiControllerView):
    shared_ingestion_admission = True

    def initial(self, request, *args, **kwargs):
        try:
            super().initial(request, *args, **kwargs)
        except RedisError as exc:
            raise EdgeAdmissionUnavailable(wait=2) from exc

    @extend_schema(
        parameters=[EDGE_HEADER],
        request=AssignmentBatch,
        responses={200: BatchReceipt, 429: None, 503: None},
    )
    def post(self, request, collector_id):
        if not hasattr(self, "verified_scope"):
            # The admission scope is derived from credentials, never from the request body.
            self.verified_scope = self.invoke(
                services.verified_collector_scope, request, collector_id
            )
        data = AssignmentBatch(data=request.data)
        data.is_valid(raise_exception=True)
        volume = sum(len(group["observations"]) for group in data.validated_data["groups"])
        try:
            with (
                admission.admit(*self.verified_scope, volume) as lease,
                transaction.atomic(),
            ):
                # Work is bounded inside the lease and commits only while it is held.
                admission.bound_statements(connection)
                receipt = self.invoke(
                    services.ingest_assignment_groups,
                    request,
                    collector_id,
                    admitted_tenant=self.verified_scope[0],
                    **data.validated_data,
                )
                lease.confirm()
            return Response(receipt)
        except admission.AdmissionLimited as exc:
            raise Throttled(wait=exc.args[0]) from exc
        except (admission.AdmissionUnavailable, OperationalError) as exc:
            # OperationalError covers a statement cancelled by the budget.
            raise EdgeAdmissionUnavailable(wait=2) from exc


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
    path(
        "edge/v2/<uuid:collector_id>/assignments/<uuid:assignment_id>/configuration/",
        AssignmentConfigurationView.as_view(),
    ),
    path(
        "edge/v2/<uuid:collector_id>/assignments/<uuid:assignment_id>/acknowledgment/",
        AssignmentAcknowledgmentView.as_view(),
    ),
    path(
        "edge/v2/<uuid:collector_id>/assignments/<uuid:assignment_id>/protocol-configuration/",
        ProtocolAssignmentView.as_view(),
    ),
    path(
        "edge/v2/<uuid:collector_id>/assignments/<uuid:assignment_id>/events/",
        AssignmentEventsView.as_view(),
    ),
    path("edge/v2/<uuid:collector_id>/batches/", AssignmentBatchView.as_view()),
    path("edge/v1/<uuid:collector_id>/configuration/", EdgeConfigurationView.as_view()),
    path("edge/v1/<uuid:collector_id>/acknowledgment/", EdgeAcknowledgeView.as_view()),
    path("edge/v1/<uuid:collector_id>/heartbeat/", EdgeHeartbeatView.as_view()),
    path("edge/v1/<uuid:collector_id>/batches/", EdgeBatchView.as_view()),
    path("bms/devices/<uuid:device_id>/<str:series>/", DeviceTelemetryView.as_view()),
]
