"""Interactive report requests and artifact downloads."""

from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from apps.reports.models import ReportDefinition, ReportFormat, ReportRun, ReportRunStatus
from apps.reports.services.access import open_artifact, report_run_status
from apps.reports.services.interactive import request_report
from apps.reports.tasks import generate_report
from django.db import transaction
from django.http import FileResponse
from django.urls import include, path
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response


class ReportRequest(serializers.Serializer):
    definition_id = serializers.UUIDField()
    output_format = serializers.CharField(max_length=10)
    parameters = serializers.DictField()


class ReportReceipt(serializers.Serializer):
    id = serializers.UUIDField()


class ReportRequestView(ReleaseControlledView):
    release_setting = "REPORT_API_ENABLED"
    permission_classes = [IsAuthenticated]

    @extend_schema(request=ReportRequest, responses={202: ReportReceipt})
    @transaction.atomic
    def post(self, request):
        organization, site = resolve_organization_scope(request)
        if site is not None:
            raise PermissionDenied("Organization-wide report context is required.")
        serializer = ReportRequest(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            run = request_report(
                user=request.user, organization=organization, **serializer.validated_data
            )
        except ReportDefinition.DoesNotExist as exc:
            raise NotFound from exc
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        transaction.on_commit(
            lambda: generate_report.delay(run.pk, str(organization.tenant.public_id))
        )
        return Response({"id": run.public_id}, status=202)


class ReportRunProgress(ReportReceipt):
    run_state = serializers.ChoiceField(choices=ReportRunStatus.values)
    output_format = serializers.ChoiceField(choices=ReportFormat.values)
    artifact_id = serializers.UUIDField(allow_null=True)


class ReportRunStatusView(ReleaseControlledView):
    release_setting = "REPORT_API_ENABLED"
    permission_classes = [IsAuthenticated]

    @extend_schema(responses=ReportRunProgress)
    def get(self, request, run_id):
        organization, site = resolve_organization_scope(request)
        if site is not None:
            raise PermissionDenied("Organization-wide report context is required.")
        try:
            progress = report_run_status(request.user, organization, run_id)
        except ReportRun.DoesNotExist as exc:
            raise NotFound from exc
        return Response(progress, headers={"Cache-Control": "private, no-store"})


class ReportDownloadView(ReleaseControlledView):
    release_setting = "REPORT_API_ENABLED"
    permission_classes = [IsAuthenticated]

    @extend_schema(responses=OpenApiTypes.BINARY)
    def get(self, request, artifact_id):
        organization, site = resolve_organization_scope(request)
        if site is not None:
            raise PermissionDenied("Organization-wide report context is required.")
        try:
            stream, filename, content_type = open_artifact(request.user, organization, artifact_id)
        except FileNotFoundError as exc:
            raise NotFound from exc
        return FileResponse(
            stream,
            as_attachment=True,
            filename=filename,
            content_type=content_type,
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )


urlpatterns = [
    path("reports/", include("api.v1.report_schedules")),
    path("reports/runs/", ReportRequestView.as_view()),
    path("reports/runs/<uuid:run_id>/", ReportRunStatusView.as_view()),
    path("reports/artifacts/<uuid:artifact_id>/", ReportDownloadView.as_view()),
]
