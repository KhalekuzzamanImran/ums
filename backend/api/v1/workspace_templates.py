"""Platform-administrator template catalog, preview and explicit application."""

from apps.organizations.models import Organization
from apps.workspace.template_catalog import apply_templates, catalog, preview_templates
from django.core.exceptions import PermissionDenied as ModelPermissionDenied
from django.urls import path
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView


class TemplateRequirement(serializers.Serializer):
    group = serializers.CharField()
    kinds = serializers.ListField(child=serializers.CharField())


class TemplateRecommendation(serializers.Serializer):
    group = serializers.CharField()
    kind = serializers.CharField()


class DashboardTemplateMetadata(serializers.Serializer):
    code = serializers.CharField()
    version = serializers.IntegerField()
    name = serializers.CharField()
    description = serializers.CharField()
    route = serializers.CharField()
    icon = serializers.CharField()
    utility = serializers.CharField(allow_null=True)
    scopes = serializers.ListField(child=serializers.CharField())
    navigation_features = serializers.ListField(child=serializers.CharField())
    widgets = serializers.DictField(child=serializers.ListField(child=serializers.CharField()))
    required = TemplateRequirement(many=True)
    recommended = TemplateRecommendation(many=True)


class DashboardTemplateCatalog(serializers.Serializer):
    templates = DashboardTemplateMetadata(many=True)


class TemplateManifestRequest(serializers.Serializer):
    organization = serializers.UUIDField()
    manifest = serializers.JSONField()
    publish = serializers.BooleanField(required=False, default=False)


class TemplateWidgetReadiness(serializers.Serializer):
    group = serializers.CharField()
    code = serializers.CharField()
    kind = serializers.CharField()
    state = serializers.CharField()


class TemplateInstanceReadiness(serializers.Serializer):
    instance = serializers.CharField()
    template = serializers.CharField()
    version = serializers.IntegerField()
    ready = serializers.BooleanField()
    widgets = TemplateWidgetReadiness(many=True)
    missing_recommended = TemplateRecommendation(many=True)


class TemplatePreview(serializers.Serializer):
    definition = serializers.JSONField()
    readiness = TemplateInstanceReadiness(many=True)


class TemplateApplication(serializers.Serializer):
    revision = serializers.UUIDField()
    version = serializers.IntegerField()
    published = serializers.BooleanField()
    created = serializers.BooleanField()
    readiness = TemplateInstanceReadiness(many=True)


class PlatformAdminView(APIView):
    permission_classes = [IsAuthenticated]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not (request.user.is_active and request.user.is_superuser):
            raise PermissionDenied


class DashboardTemplateCatalogView(PlatformAdminView):
    @extend_schema(responses=DashboardTemplateCatalog)
    def get(self, request):
        return Response(DashboardTemplateCatalog({"templates": catalog()}).data)


def _manifest_request(request):
    serializer = TemplateManifestRequest(data=request.data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


class DashboardTemplatePreviewView(PlatformAdminView):
    @extend_schema(request=TemplateManifestRequest, responses=TemplatePreview)
    def post(self, request):
        values = _manifest_request(request)
        try:
            result = preview_templates(values["organization"], values["manifest"])
        except Organization.DoesNotExist as exc:
            raise NotFound from exc
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return Response(TemplatePreview(result).data)


class DashboardTemplateApplicationView(PlatformAdminView):
    @extend_schema(
        request=TemplateManifestRequest,
        responses={200: TemplateApplication, 201: TemplateApplication, 400: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        values = _manifest_request(request)
        try:
            result = apply_templates(
                values["organization"],
                values["manifest"],
                actor=request.user,
                publish=values["publish"],
            )
        except Organization.DoesNotExist as exc:
            raise NotFound from exc
        except ModelPermissionDenied as exc:
            raise PermissionDenied from exc
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        revision = result["revision"]
        body = {
            "revision": revision.public_id,
            "version": revision.version,
            "published": revision.published_at is not None,
            "created": result["created"],
            "readiness": result["readiness"],
        }
        return Response(TemplateApplication(body).data, status=201 if result["created"] else 200)


urlpatterns = [
    path(
        "workspace/templates/",
        DashboardTemplateCatalogView.as_view(),
        name="workspace-templates",
    ),
    path(
        "workspace/templates/preview/",
        DashboardTemplatePreviewView.as_view(),
        name="workspace-template-preview",
    ),
    path(
        "workspace/templates/apply/",
        DashboardTemplateApplicationView.as_view(),
        name="workspace-template-apply",
    ),
]
