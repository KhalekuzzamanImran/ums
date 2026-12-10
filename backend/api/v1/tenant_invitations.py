from api.release import ReleaseControlledView
from api.v1.tenant_admin import AdminView, MembershipRole, MembershipScope, _validated
from apps.organizations.models import InvitationStatus, UserInvitation
from apps.organizations.services import invitations
from apps.organizations.services.invitation_delivery import DeliveryUnavailable
from django.core.exceptions import PermissionDenied as ModelPermissionDenied
from django.core.exceptions import ValidationError as ModelValidationError
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

STATES = [*InvitationStatus.values, "EXPIRED"]


class InvitationQuery(serializers.Serializer):
    status = serializers.ChoiceField(STATES, required=False)
    page = serializers.IntegerField(min_value=1, max_value=200, required=False)


class InvitationInput(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    role = serializers.UUIDField()
    scope = MembershipScope(required=False)


class InvitationDocument(serializers.Serializer):
    id = serializers.UUIDField()
    email = serializers.EmailField()
    role = MembershipRole()
    scope = MembershipScope()
    status = serializers.ChoiceField(STATES)
    account = serializers.ChoiceField(["new", "existing"])
    expires_at = serializers.DateTimeField()
    invited_by = serializers.EmailField()
    created_at = serializers.DateTimeField()
    accepted_at = serializers.DateTimeField(allow_null=True)
    delivery = serializers.ChoiceField(["manual", "synthetic"])


class IssuedInvitation(InvitationDocument):
    activation_link = serializers.URLField(required=False)


class InvitationPage(serializers.Serializer):
    results = InvitationDocument(many=True)
    page = serializers.IntegerField()
    has_next = serializers.BooleanField()


class InvitationRoles(serializers.Serializer):
    results = MembershipRole(many=True)


class InvitationDeliveryUnavailable(APIException):
    status_code = 503


class InvitationAdminView(AdminView):
    release_setting = "TENANT_INVITATIONS_API_ENABLED"

    def run(self, call, *args, **kwargs):
        try:
            return super().run(call, *args, **kwargs)
        except UserInvitation.DoesNotExist as exc:
            raise NotFound from exc
        except DeliveryUnavailable as exc:
            raise InvitationDeliveryUnavailable(str(exc)) from exc


class InvitationsView(InvitationAdminView):
    @extend_schema(
        operation_id="api_v1_admin_invitations_list",
        parameters=[InvitationQuery],
        responses=InvitationPage,
    )
    def get(self, request):
        organization = self.organization(request)
        query = InvitationQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        return self.run(
            lambda: invitations.list_invitations(request.user, organization, **query.validated_data)
        )

    @extend_schema(request=InvitationInput, responses={201: IssuedInvitation})
    def post(self, request):
        organization = self.organization(request)
        return self.run(
            invitations.create_invitation,
            request.user,
            organization,
            _validated(InvitationInput, request),
            status=201,
        )


class InvitationRolesView(InvitationAdminView):
    @extend_schema(responses=InvitationRoles)
    def get(self, request):
        organization = self.organization(request)
        return self.run(
            lambda: {"results": invitations.assignable_roles(request.user, organization)}
        )


class InvitationDetailView(InvitationAdminView):
    @extend_schema(responses=InvitationDocument)
    def get(self, request, invitation_id):
        return self.run(
            invitations.get_invitation, request.user, self.organization(request), invitation_id
        )


class InvitationResendView(InvitationAdminView):
    @extend_schema(request=None, responses={201: IssuedInvitation})
    def post(self, request, invitation_id):
        return self.run(
            invitations.resend_invitation,
            request.user,
            self.organization(request),
            invitation_id,
            status=201,
        )


class InvitationRevokeView(InvitationAdminView):
    @extend_schema(request=None, responses=InvitationDocument)
    def post(self, request, invitation_id):
        return self.run(
            invitations.revoke_invitation, request.user, self.organization(request), invitation_id
        )


class InvitationToken(serializers.Serializer):
    token = serializers.RegexField(r"\A[A-Za-z0-9_-]{43}\Z", max_length=43, trim_whitespace=False)


class InvitationAcceptance(InvitationToken):
    password = serializers.CharField(max_length=128, trim_whitespace=False, write_only=True)
    first_name = serializers.CharField(max_length=150, allow_blank=True, required=False)
    last_name = serializers.CharField(max_length=150, allow_blank=True, required=False)


class AcceptedInvitation(serializers.Serializer):
    email = serializers.EmailField()
    organization = serializers.CharField()


class InvitationPreview(AcceptedInvitation):
    account = serializers.ChoiceField(["new", "existing"])
    expires_at = serializers.DateTimeField()


class InvitationTokenView(ReleaseControlledView):
    release_setting = "TENANT_INVITATIONS_API_ENABLED"
    authentication_classes = []
    permission_classes = [AllowAny]

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response

    def process(self, operation, serializer, request):
        values = _validated(serializer, request)
        try:
            return Response(operation(**values))
        except invitations.InvalidInvitation as exc:
            raise NotFound("This invitation is no longer available.") from exc
        except ModelPermissionDenied as exc:
            raise PermissionDenied(str(exc)) from exc
        except ModelValidationError as exc:
            raise ValidationError({"detail": exc.messages}) from exc


class InvitationPreviewView(InvitationTokenView):
    @extend_schema(request=InvitationToken, responses=InvitationPreview)
    def post(self, request):
        return self.process(invitations.inspect_invitation, InvitationToken, request)


class InvitationAcceptView(InvitationTokenView):
    @extend_schema(request=InvitationAcceptance, responses=AcceptedInvitation)
    def post(self, request):
        return self.process(invitations.accept_invitation, InvitationAcceptance, request)


urlpatterns = [
    path("admin/invitations/", InvitationsView.as_view(), name="admin-invitations"),
    path("admin/invitations/roles/", InvitationRolesView.as_view(), name="admin-invitation-roles"),
    path(
        "admin/invitations/<uuid:invitation_id>/",
        InvitationDetailView.as_view(),
        name="admin-invitation",
    ),
    path(
        "admin/invitations/<uuid:invitation_id>/resend/",
        InvitationResendView.as_view(),
        name="admin-invitation-resend",
    ),
    path(
        "admin/invitations/<uuid:invitation_id>/revoke/",
        InvitationRevokeView.as_view(),
        name="admin-invitation-revoke",
    ),
    path("auth/invitations/preview/", InvitationPreviewView.as_view(), name="invitation-preview"),
    path("auth/invitations/accept/", InvitationAcceptView.as_view(), name="invitation-accept"),
]
