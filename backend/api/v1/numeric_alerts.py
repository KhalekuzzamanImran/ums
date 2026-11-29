from api.bounded_json import BoundedJSONParser
from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from apps.alerts.models import AlertInstance
from apps.alerts.services.interactive import (
    AlertTransitionError,
    get_numeric_alert,
    transition_numeric_alert,
)
from django.core.exceptions import PermissionDenied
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

    @extend_schema(responses=NumericAlertResult)
    def get(self, request, alert_id):
        organization, site = resolve_organization_scope(request)
        try:
            result = get_numeric_alert(
                request.user, organization, alert_id, site=site, location=request.location_context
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
                **action.validated_data,
            )
        except (AlertInstance.DoesNotExist, PermissionDenied) as exc:
            raise NotFound from exc
        except AlertTransitionError as exc:
            raise AlertTransitionConflict(str(exc)) from exc
        return Response(NumericAlertResult(result).data)


urlpatterns = [
    path("alerts/numeric/<uuid:alert_id>/", NumericAlertView.as_view(), name="numeric-alert")
]
