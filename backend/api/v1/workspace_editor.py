"""Workspace revision editing for the platform dashboard editor (UI-06).

Additive to the ``configure_workspace`` management command: the same
``save_workspace`` service validates every binding and appends immutable
revisions. Editing stays platform-superuser only, exactly as the command,
and still requires a current membership in the organization's tenant.
"""

from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from apps.workspace.models import WorkspaceRevision
from apps.workspace.services import RevisionConflict, save_workspace
from django.core.exceptions import PermissionDenied as ModelPermissionDenied
from django.core.exceptions import ValidationError as ModelValidationError
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import APIException, PermissionDenied
from rest_framework.response import Response


class WorkspaceRevisionSummary(serializers.Serializer):
    public_id = serializers.UUIDField()
    version = serializers.IntegerField()
    published_at = serializers.DateTimeField(allow_null=True)
    created_at = serializers.DateTimeField()
    definition = serializers.JSONField()


class WorkspaceRevisionState(serializers.Serializer):
    latest = WorkspaceRevisionSummary(allow_null=True)
    published = WorkspaceRevisionSummary(allow_null=True)


class WorkspaceRevisionSave(serializers.Serializer):
    definition = serializers.JSONField()
    base_version = serializers.IntegerField(allow_null=True, min_value=1)
    publish = serializers.BooleanField(default=False)

    def validate_definition(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("A workspace definition object is required.")
        return value


class WorkspaceRevisionConflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_code = "revision_conflict"


def _summary(revision):
    if revision is None:
        return None
    return {
        "public_id": revision.public_id,
        "version": revision.version,
        "published_at": revision.published_at,
        "created_at": revision.created_at,
        "definition": revision.definition,
    }


class WorkspaceRevisionsView(ReleaseControlledView):
    release_setting = "WORKSPACE_EDITOR_API_ENABLED"

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        resolve_organization_scope(request)
        if request.site_context is not None or request.location_context is not None:
            raise PermissionDenied("Workspace revisions are edited in organization context.")
        if not request.user.is_superuser:
            raise PermissionDenied("Platform administrator required.")

    @extend_schema(responses=WorkspaceRevisionState)
    def get(self, request):
        revisions = WorkspaceRevision.objects.filter(organization=request.organization)
        return Response(
            {
                "latest": _summary(revisions.order_by("-version").first()),
                "published": _summary(
                    revisions.filter(published_at__isnull=False).order_by("-version").first()
                ),
            },
            headers={"Cache-Control": "no-store"},
        )

    @extend_schema(
        request=WorkspaceRevisionSave,
        responses={201: WorkspaceRevisionSummary, 409: None},
    )
    def post(self, request):
        body = WorkspaceRevisionSave(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            revision = save_workspace(
                request.organization.public_id,
                body.validated_data["definition"],
                actor=request.user,
                publish=body.validated_data["publish"],
                expected_version=body.validated_data["base_version"],
            )
        except RevisionConflict as exc:
            raise WorkspaceRevisionConflict(
                {"detail": str(exc), "latest_version": exc.latest_version}
            ) from exc
        except ModelPermissionDenied as exc:
            raise PermissionDenied from exc
        except (ValueError, KeyError, TypeError, ModelValidationError) as exc:
            raise serializers.ValidationError({"definition": [str(exc)]}) from exc
        return Response(_summary(revision), status=status.HTTP_201_CREATED)


urlpatterns = [path("workspace/revisions/", WorkspaceRevisionsView.as_view())]
