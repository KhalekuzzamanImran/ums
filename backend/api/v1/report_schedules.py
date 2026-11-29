from api.bounded_json import BoundedJSONParser
from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from apps.reports.models import ReportFormat, ReportRun
from apps.reports.services.access import authorize_report_data, may_run_organization_report
from apps.reports.services.scheduling import configure_schedule, set_schedule_active
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response


class ScheduleInput(serializers.Serializer):
    definition_id = serializers.UUIDField()
    name = serializers.CharField(max_length=200)
    expression = serializers.CharField(max_length=100)
    zone = serializers.CharField(max_length=64)
    output_format = serializers.ChoiceField(choices=ReportFormat.values)
    parameters = serializers.DictField()
    lookback_hours = serializers.IntegerField(required=False, min_value=1, max_value=744)


class ScheduleActivation(serializers.Serializer):
    active = serializers.BooleanField()


class ScheduleResult(serializers.Serializer):
    id = serializers.UUIDField(source="public_id")
    active = serializers.BooleanField(source="is_active")
    next_run_at = serializers.DateTimeField(allow_null=True)


class ScheduledRunResult(serializers.Serializer):
    id = serializers.UUIDField(source="public_id")
    scheduled_for = serializers.DateTimeField()
    status = serializers.CharField()


class ScheduleView(ReleaseControlledView):
    release_setting = "REPORT_API_ENABLED"
    parser_classes = [BoundedJSONParser]

    @staticmethod
    def organization(request):
        organization, site = resolve_organization_scope(request)
        if site is not None:
            raise PermissionDenied("Organization-wide report context is required.")
        return organization


class ScheduleCreateView(ScheduleView):
    @extend_schema(request=ScheduleInput, responses={201: ScheduleResult})
    def post(self, request):
        org = self.organization(request)
        data = ScheduleInput(data=request.data)
        data.is_valid(raise_exception=True)
        try:
            schedule = configure_schedule(
                organization=org, actor=request.user, **data.validated_data
            )
        except ObjectDoesNotExist as exc:
            raise NotFound from exc
        except (ValueError, ValidationError) as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return Response(ScheduleResult(schedule).data, status=201)


class ScheduleActivationView(ScheduleView):
    @extend_schema(request=ScheduleActivation, responses=ScheduleResult)
    def post(self, request, schedule_id):
        org = self.organization(request)
        data = ScheduleActivation(data=request.data)
        data.is_valid(raise_exception=True)
        try:
            schedule = set_schedule_active(
                organization=org, actor=request.user, schedule_id=schedule_id, **data.validated_data
            )
        except ObjectDoesNotExist as exc:
            raise NotFound from exc
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return Response(ScheduleResult(schedule).data)


class ScheduleHistoryView(ScheduleView):
    @extend_schema(responses=ScheduledRunResult(many=True))
    def get(self, request, schedule_id):
        org = self.organization(request)
        if not may_run_organization_report(request.user, org, "reports.add_reportrun"):
            raise PermissionDenied
        runs = (
            ReportRun.objects.filter(
                organization=org,
                schedule__public_id=schedule_id,
                schedule__organization=org,
                requested_by=request.user,
                trigger_type="SCHEDULED",
                scheduled_for__isnull=False,
            )
            .select_related("definition")
            .order_by("-scheduled_for", "-pk")[:50]
        )
        visible = []
        for run in runs:
            try:
                authorize_report_data(request.user, org, run)
            except (ObjectDoesNotExist, PermissionDenied):
                continue
            visible.append(run)
        return Response(
            ScheduledRunResult(visible, many=True).data,
            headers={"Cache-Control": "private, no-store"},
        )


urlpatterns = [
    path("schedules/", ScheduleCreateView.as_view(), name="report-schedule-create"),
    path(
        "schedules/<uuid:schedule_id>/activation/",
        ScheduleActivationView.as_view(),
        name="report-schedule-activation",
    ),
    path(
        "schedules/<uuid:schedule_id>/runs/",
        ScheduleHistoryView.as_view(),
        name="report-schedule-history",
    ),
]
