from api.bounded_json import BoundedJSONParser
from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from apps.alerts.models import AlertInstance
from apps.alerts.services.derived_incidents import (
    derived_incident_events,
    get_derived_incident,
    transition_derived_incident,
)
from apps.alerts.services.interactive import (
    AlertTransitionError,
    get_numeric_alert,
    transition_numeric_alert,
)
from apps.alerts.services.measurement_monitor import MONITOR_SCHEME
from apps.alerts.services.numeric_evaluation import (
    ALERT_FEATURE,
    SCHEME,
    _context,
    _observation_scope,
)
from apps.capabilities.effective import feature_allows_device
from apps.devices.models import Device
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.shortcuts import get_object_or_404
from django.urls import path
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import serializers
from rest_framework.exceptions import APIException, NotFound
from rest_framework.response import Response


class AlertTransitionConflict(APIException):
    status_code = 409
    default_code = "invalid_alert_transition"


class NumericAlertResult(serializers.Serializer):
    id = serializers.UUIDField(source="public_id")
    rule = serializers.UUIDField(source="rule.public_id")
    site = serializers.UUIDField(source="site.public_id")
    device = serializers.UUIDField(source="device.public_id")
    status = serializers.CharField()
    severity = serializers.CharField()
    title = serializers.CharField()
    first_triggered_at = serializers.DateTimeField()
    last_triggered_at = serializers.DateTimeField()
    acknowledged_at = serializers.DateTimeField(allow_null=True)
    resolved_at = serializers.DateTimeField(allow_null=True)


class NumericAlertAction(serializers.Serializer):
    action = serializers.ChoiceField(choices=("acknowledge", "resolve"))


class NumericAlertView(ReleaseControlledView):
    release_setting = "ALERT_API_ENABLED"
    parser_classes = (BoundedJSONParser,)
    schemes = (SCHEME,)

    @extend_schema(responses=NumericAlertResult)
    def get(self, request, alert_id):
        organization, site = resolve_organization_scope(request)
        try:
            result = get_numeric_alert(
                request.user,
                organization,
                alert_id,
                site=site,
                location=request.location_context,
                schemes=self.schemes,
            )
        except (AlertInstance.DoesNotExist, PermissionDenied) as exc:
            raise NotFound from exc
        return Response(NumericAlertResult(result).data)

    @extend_schema(
        request=NumericAlertAction,
        responses={
            200: NumericAlertResult,
            409: OpenApiResponse(description="Invalid alert transition."),
        },
    )
    def post(self, request, alert_id):
        organization, site = resolve_organization_scope(request)
        action = NumericAlertAction(data=request.data)
        action.is_valid(raise_exception=True)
        try:
            result = transition_numeric_alert(
                request.user,
                organization,
                alert_id,
                site=site,
                location=request.location_context,
                schemes=self.schemes,
                **action.validated_data,
            )
        except (AlertInstance.DoesNotExist, PermissionDenied) as exc:
            raise NotFound from exc
        except AlertTransitionError as exc:
            raise AlertTransitionConflict(str(exc)) from exc
        return Response(NumericAlertResult(result).data)


class OperationalAlertView(NumericAlertView):
    schemes = (SCHEME, MONITOR_SCHEME)


class AlertOccurrenceResult(serializers.Serializer):
    event = serializers.CharField(source="occurrence_type")
    at = serializers.DateTimeField(source="occurred_at")
    numeric_value = serializers.DecimalField(max_digits=30, decimal_places=12, allow_null=True)
    state_value = serializers.CharField()


class AlertEventList(serializers.Serializer):
    results = AlertOccurrenceResult(many=True)
    truncated = serializers.BooleanField()


class AlertEventsView(ReleaseControlledView):
    release_setting = "ALERT_API_ENABLED"

    @extend_schema(responses=AlertEventList)
    def get(self, request, alert_id):
        organization, site = resolve_organization_scope(request)
        try:
            alert = get_numeric_alert(
                request.user,
                organization,
                alert_id,
                site=site,
                location=request.location_context,
                schemes=(SCHEME, MONITOR_SCHEME),
            )
        except (AlertInstance.DoesNotExist, PermissionDenied) as exc:
            raise NotFound from exc
        rows = list(alert.occurrences.order_by("-occurred_at", "-pk")[:101])
        return Response(AlertEventList({"results": rows[:100], "truncated": len(rows) > 100}).data)


class DerivedIncidentResult(NumericAlertResult):
    device = None
    site = serializers.UUIDField(source="site.public_id", allow_null=True)


class DerivedIncidentView(ReleaseControlledView):
    release_setting = "ALERT_API_ENABLED"
    parser_classes = (BoundedJSONParser,)

    @extend_schema(responses=DerivedIncidentResult)
    def get(self, request, alert_id):
        org, site = resolve_organization_scope(request)
        try:
            alert = get_derived_incident(
                request.user, org, alert_id, site=site, location=request.location_context
            )
        except (ObjectDoesNotExist, PermissionDenied, ValueError) as exc:
            raise NotFound from exc
        return Response(DerivedIncidentResult(alert).data)

    @extend_schema(
        request=NumericAlertAction,
        responses={
            200: DerivedIncidentResult,
            409: OpenApiResponse(description="Invalid transition."),
        },
    )
    def post(self, request, alert_id):
        org, site = resolve_organization_scope(request)
        action = NumericAlertAction(data=request.data)
        action.is_valid(raise_exception=True)
        try:
            alert = transition_derived_incident(
                request.user,
                org,
                alert_id,
                site=site,
                location=request.location_context,
                **action.validated_data,
            )
        except AlertTransitionError as exc:
            raise AlertTransitionConflict(str(exc)) from exc
        except (ObjectDoesNotExist, PermissionDenied, ValueError) as exc:
            raise NotFound from exc
        return Response(DerivedIncidentResult(alert).data)


class DerivedIncidentEventsView(ReleaseControlledView):
    release_setting = "ALERT_API_ENABLED"

    @extend_schema(responses=AlertEventList)
    def get(self, request, alert_id):
        org, site = resolve_organization_scope(request)
        try:
            rows = derived_incident_events(
                request.user, org, alert_id, site=site, location=request.location_context
            )
        except (ObjectDoesNotExist, PermissionDenied, ValueError) as exc:
            raise NotFound from exc
        return Response(AlertEventList({"results": rows[:100], "truncated": len(rows) > 100}).data)


class OperationalAlertQuery(serializers.Serializer):
    device = serializers.UUIDField()
    active_only = serializers.BooleanField(required=False, default=False)


class OperationalAlertList(serializers.Serializer):
    results = NumericAlertResult(many=True)
    truncated = serializers.BooleanField()


class OperationalAlertListView(ReleaseControlledView):
    release_setting = "ALERT_API_ENABLED"

    @extend_schema(
        operation_id="operational_alerts_list",
        parameters=[OperationalAlertQuery],
        responses=OperationalAlertList,
    )
    def get(self, request):
        organization, site = resolve_organization_scope(request)
        query = OperationalAlertQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        devices = Device.objects.filter(
            organization=organization,
            is_active=True,
            site__is_active=True,
        ).select_related("site", "location")
        if site:
            devices = devices.filter(site=site)
        if request.location_context:
            devices = devices.filter(location=request.location_context)
        device = get_object_or_404(devices, public_id=query.validated_data["device"])
        if (device.location_id and not device.location.is_active) or not feature_allows_device(
            request.user, organization, device, ALERT_FEATURE, "alerts.view_alertinstance"
        ):
            raise NotFound
        alerts = AlertInstance.objects.filter(
            organization=organization,
            rule__organization=organization,
            device=device,
            site=device.site,
            context__evaluator__in=(SCHEME, MONITOR_SCHEME),
            context__ownership=_context(_observation_scope(organization, device)),
        ).select_related("rule", "device", "site")
        if query.validated_data["active_only"]:
            alerts = alerts.filter(status__in=("OPEN", "ACKNOWLEDGED"))
        rows = list(alerts.order_by("-last_triggered_at", "-pk")[:101])
        return Response(
            OperationalAlertList({"results": rows[:100], "truncated": len(rows) > 100}).data
        )


urlpatterns = [
    path("alerts/derived/<uuid:alert_id>/", DerivedIncidentView.as_view(), name="derived-incident"),
    path(
        "alerts/derived/<uuid:alert_id>/events/",
        DerivedIncidentEventsView.as_view(),
        name="derived-incident-events",
    ),
    path("alerts/instances/", OperationalAlertListView.as_view(), name="operational-alert-list"),
    path("alerts/numeric/<uuid:alert_id>/", NumericAlertView.as_view(), name="numeric-alert"),
    path(
        "alerts/instances/<uuid:alert_id>/",
        OperationalAlertView.as_view(),
        name="operational-alert",
    ),
    path(
        "alerts/instances/<uuid:alert_id>/events/",
        AlertEventsView.as_view(),
        name="operational-alert-events",
    ),
]
