"""Platform-administrator onboarding preview, application, export and history."""

from api.v1.workspace_templates import PlatformAdminView
from apps.configuration.models import OnboardingRevision
from apps.configuration.services.onboarding import (
    apply_onboarding,
    export_onboarding,
    onboarding_history,
    preview_onboarding,
)
from django.core.exceptions import ObjectDoesNotExist
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response


class OnboardingRequest(serializers.Serializer):
    manifest = serializers.JSONField()
    publish_workspace = serializers.BooleanField(required=False, default=False)


class OnboardingAction(serializers.Serializer):
    section = serializers.CharField()
    ref = serializers.CharField(allow_null=True)
    action = serializers.ChoiceField(choices=("CREATED", "UNCHANGED", "APPLIED"))
    id = serializers.UUIDField()


class OnboardingResult(serializers.Serializer):
    preview = serializers.BooleanField()
    created = serializers.BooleanField(required=False)
    schema = serializers.CharField()
    checksum = serializers.CharField()
    tenant = serializers.UUIDField()
    organization = serializers.UUIDField()
    revision = serializers.UUIDField(allow_null=True)
    version = serializers.IntegerField(allow_null=True)
    actions = OnboardingAction(many=True)
    references = serializers.DictField(child=serializers.CharField())
    readiness = serializers.JSONField()


class OnboardingExport(serializers.Serializer):
    schema = serializers.CharField()
    version = serializers.IntegerField()
    checksum = serializers.CharField()
    applied_at = serializers.DateTimeField()
    manifest = serializers.JSONField()
    references = serializers.DictField(child=serializers.CharField())


class OnboardingHistoryEntry(serializers.Serializer):
    revision = serializers.UUIDField()
    version = serializers.IntegerField()
    checksum = serializers.CharField()
    applied_at = serializers.DateTimeField()
    applied_by = serializers.UUIDField()
    created = serializers.IntegerField()


def _manifest(request):
    serializer = OnboardingRequest(data=request.data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _invalid(exc):
    return serializers.ValidationError(str(exc))


class OnboardingPreviewView(PlatformAdminView):
    @extend_schema(request=OnboardingRequest, responses=OnboardingResult)
    def post(self, request):
        values = _manifest(request)
        try:
            return Response(
                OnboardingResult(preview_onboarding(values["manifest"], actor=request.user)).data
            )
        except ObjectDoesNotExist as exc:
            raise _invalid(exc) from exc
        except ValueError as exc:
            raise _invalid(exc) from exc


class OnboardingApplyView(PlatformAdminView):
    @extend_schema(
        request=OnboardingRequest, responses={200: OnboardingResult, 201: OnboardingResult}
    )
    def post(self, request):
        values = _manifest(request)
        try:
            result = apply_onboarding(
                values["manifest"],
                actor=request.user,
                publish_workspace=values["publish_workspace"],
            )
        except ObjectDoesNotExist as exc:
            raise _invalid(exc) from exc
        except ValueError as exc:
            raise _invalid(exc) from exc
        return Response(OnboardingResult(result).data, status=201 if result["created"] else 200)


class OnboardingExportView(PlatformAdminView):
    @extend_schema(responses=OnboardingExport)
    def get(self, request, organization_id):
        try:
            return Response(
                OnboardingExport(export_onboarding(organization_id, actor=request.user)).data
            )
        except OnboardingRevision.DoesNotExist as exc:
            raise NotFound from exc


class OnboardingHistoryView(PlatformAdminView):
    @extend_schema(responses=OnboardingHistoryEntry(many=True))
    def get(self, request, organization_id):
        return Response(
            OnboardingHistoryEntry(
                onboarding_history(organization_id, actor=request.user), many=True
            ).data
        )


urlpatterns = [
    path("onboarding/preview/", OnboardingPreviewView.as_view(), name="onboarding-preview"),
    path("onboarding/apply/", OnboardingApplyView.as_view(), name="onboarding-apply"),
    path(
        "onboarding/organizations/<uuid:organization_id>/export/",
        OnboardingExportView.as_view(),
        name="onboarding-export",
    ),
    path(
        "onboarding/organizations/<uuid:organization_id>/history/",
        OnboardingHistoryView.as_view(),
        name="onboarding-history",
    ),
]


class ActivationRequest(serializers.Serializer):
    manifest = serializers.JSONField()


class ActivationAction(serializers.Serializer):
    section = serializers.CharField()
    ref = serializers.CharField(allow_null=True)
    action = serializers.ChoiceField(choices=("CREATED", "UNCHANGED", "ACTIVATED", "DEACTIVATED"))
    id = serializers.UUIDField()


class ActivationResult(serializers.Serializer):
    preview = serializers.BooleanField()
    revision = serializers.UUIDField(required=False)
    version = serializers.IntegerField(required=False)
    actions = ActivationAction(many=True)
    references = serializers.DictField(child=serializers.CharField(), required=False)
    status = serializers.JSONField()
    collector_credentials = serializers.DictField(
        child=serializers.CharField(),
        required=False,
        help_text="Newly issued collector credentials; returned once and never stored.",
    )


def _activation(request, function):
    from apps.configuration.services import onboarding_activation as activation

    serializer = ActivationRequest(data=request.data)
    serializer.is_valid(raise_exception=True)
    try:
        return getattr(activation, function)(
            serializer.validated_data["manifest"], actor=request.user
        )
    except ObjectDoesNotExist as exc:
        raise _invalid(exc) from exc
    except ValueError as exc:
        raise _invalid(exc) from exc


class ActivationPreviewView(PlatformAdminView):
    @extend_schema(request=ActivationRequest, responses=ActivationResult)
    def post(self, request):
        return Response(ActivationResult(_activation(request, "preview_activation")).data)


class ActivationApplyView(PlatformAdminView):
    @extend_schema(request=ActivationRequest, responses=ActivationResult)
    def post(self, request):
        result = _activation(request, "activate_onboarding")
        response = Response(ActivationResult(result).data)
        response["Cache-Control"] = "no-store"
        return response


urlpatterns += [
    path(
        "onboarding/activation/preview/",
        ActivationPreviewView.as_view(),
        name="onboarding-activation-preview",
    ),
    path(
        "onboarding/activation/apply/",
        ActivationApplyView.as_view(),
        name="onboarding-activation-apply",
    ),
]
