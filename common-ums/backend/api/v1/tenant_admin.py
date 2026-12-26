"""Organization administration for tenant administrators (UI-14), behind TENANT_ADMIN_API_ENABLED.

All routes run in organization context (no site or location header) and delegate every
authorization and escalation decision to ``apps.organizations.services.administration``.
"""

from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from apps.licensing.continuity import OPERATIONS
from apps.licensing.entitlements import LICENSE_STATES
from apps.licensing.visibility import tenant_entitlements
from apps.organizations.models import OrganizationMembership, Role
from apps.organizations.services import administration as admin
from django.core.exceptions import PermissionDenied as ModelPermissionDenied
from django.core.exceptions import ValidationError as ModelValidationError
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

NO_STORE = {"Cache-Control": "private, no-store"}


class AdminView(ReleaseControlledView):
    release_setting = "TENANT_ADMIN_API_ENABLED"
    permission_classes = [IsAuthenticated]

    def organization(self, request):
        organization, site = resolve_organization_scope(request)
        if site is not None:
            raise ValidationError({"detail": "Administration runs in organization context."})
        return organization

    def run(self, call, *args, status=200, **kwargs):
        try:
            body = call(*args, **kwargs)
        except ModelPermissionDenied as exc:
            raise PermissionDenied(str(exc) or None) from exc
        except ModelValidationError as exc:
            raise ValidationError({"detail": exc.messages}) from exc
        except (Role.DoesNotExist, OrganizationMembership.DoesNotExist) as exc:
            raise NotFound from exc
        return Response(body, status=status, headers=NO_STORE)


class AssignablePermission(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()


class AssignablePermissions(serializers.Serializer):
    results = AssignablePermission(many=True)


class PermissionsView(AdminView):
    @extend_schema(responses=AssignablePermissions)
    def get(self, request):
        organization = self.organization(request)

        def body():
            admin.require(request.user, organization, "organizations.view_role")
            return {"results": admin.assignable_permissions(request.user, organization)}

        return self.run(body)


class AdminRole(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    description = serializers.CharField(allow_blank=True)
    system = serializers.BooleanField()
    active = serializers.BooleanField()
    permissions = serializers.ListField(child=serializers.CharField())
    members = serializers.IntegerField()


class AdminRoles(serializers.Serializer):
    results = AdminRole(many=True)


class RoleInput(serializers.Serializer):
    code = serializers.CharField(max_length=80, required=False)
    name = serializers.CharField(max_length=150, required=False)
    description = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    permissions = serializers.ListField(child=serializers.CharField(), required=False)
    active = serializers.BooleanField(required=False)


class RolesView(AdminView):
    @extend_schema(responses=AdminRoles)
    def get(self, request):
        organization = self.organization(request)
        return self.run(lambda: {"results": admin.list_roles(request.user, organization)})

    @extend_schema(request=RoleInput, responses={201: AdminRole})
    def post(self, request):
        organization = self.organization(request)
        values = _validated(RoleInput, request)
        return self.run(admin.create_role, request.user, organization, values, status=201)


class RoleView(AdminView):
    @extend_schema(request=RoleInput, responses=AdminRole)
    def patch(self, request, role_id):
        organization = self.organization(request)
        values = _validated(RoleInput, request, partial=True)
        values.pop("code", None)
        return self.run(admin.update_role, request.user, organization, role_id, values)


class MembershipUser(serializers.Serializer):
    id = serializers.UUIDField()
    email = serializers.EmailField()
    name = serializers.CharField(allow_blank=True)
    active = serializers.BooleanField()


class MembershipRole(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()


class MembershipScope(serializers.Serializer):
    level = serializers.ChoiceField(["organization", "unit", "site", "location"])
    id = serializers.UUIDField(allow_null=True, required=False)
    name = serializers.CharField(allow_null=True, required=False)


class AdminMembership(serializers.Serializer):
    id = serializers.UUIDField()
    user = MembershipUser()
    role = MembershipRole()
    scope = MembershipScope()
    valid_from = serializers.DateTimeField(allow_null=True)
    valid_to = serializers.DateTimeField(allow_null=True)
    current = serializers.BooleanField()


class AdminMembershipPage(serializers.Serializer):
    results = AdminMembership(many=True)
    page = serializers.IntegerField()
    has_next = serializers.BooleanField()


class MembershipQuery(serializers.Serializer):
    q = serializers.CharField(max_length=100, required=False, allow_blank=True)
    role = serializers.UUIDField(required=False)
    page = serializers.IntegerField(min_value=1, max_value=200, required=False)


class MembershipInput(serializers.Serializer):
    email = serializers.EmailField(required=False)
    role = serializers.UUIDField(required=False)
    scope = MembershipScope(required=False)
    valid_from = serializers.DateTimeField(required=False, allow_null=True)
    valid_to = serializers.DateTimeField(required=False, allow_null=True)


class MembershipsView(AdminView):
    @extend_schema(parameters=[MembershipQuery], responses=AdminMembershipPage)
    def get(self, request):
        organization = self.organization(request)
        query = MembershipQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        values = query.validated_data
        return self.run(
            admin.list_memberships,
            request.user,
            organization,
            query=values.get("q", ""),
            role=values.get("role"),
            page=values.get("page", 1),
        )

    @extend_schema(request=MembershipInput, responses={201: AdminMembership})
    def post(self, request):
        organization = self.organization(request)
        values = _validated(MembershipInput, request)
        return self.run(admin.create_membership, request.user, organization, values, status=201)


class MembershipView(AdminView):
    @extend_schema(request=MembershipInput, responses=AdminMembership)
    def patch(self, request, membership_id):
        organization = self.organization(request)
        values = _validated(MembershipInput, request, partial=True)
        values.pop("email", None)
        values.pop("scope", None)
        return self.run(admin.update_membership, request.user, organization, membership_id, values)


class MembershipRevokeView(AdminView):
    @extend_schema(request=None, responses=AdminMembership)
    def post(self, request, membership_id):
        organization = self.organization(request)
        return self.run(admin.revoke_membership, request.user, organization, membership_id)


class AuditQuery(serializers.Serializer):
    category = serializers.CharField(max_length=30, required=False)
    action = serializers.CharField(max_length=30, required=False)
    outcome = serializers.CharField(max_length=20, required=False)
    actor = serializers.EmailField(required=False)
    since = serializers.DateTimeField(required=False)
    until = serializers.DateTimeField(required=False)
    page = serializers.IntegerField(min_value=1, max_value=200, required=False)


class AdminAuditEvent(serializers.Serializer):
    id = serializers.UUIDField()
    occurred_at = serializers.DateTimeField()
    category = serializers.CharField()
    action = serializers.CharField()
    outcome = serializers.CharField()
    actor_type = serializers.CharField()
    actor = serializers.CharField(allow_blank=True)
    object_type = serializers.CharField(allow_blank=True)
    object_id = serializers.CharField(allow_blank=True)
    object_repr = serializers.CharField(allow_blank=True)
    message = serializers.CharField(allow_blank=True)
    request_id = serializers.UUIDField(allow_null=True)


class AdminAuditPage(serializers.Serializer):
    results = AdminAuditEvent(many=True)
    page = serializers.IntegerField()
    has_next = serializers.BooleanField()


class AuditView(AdminView):
    @extend_schema(parameters=[AuditQuery], responses=AdminAuditPage)
    def get(self, request):
        organization = self.organization(request)
        query = AuditQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        filters = dict(query.validated_data)
        page = filters.pop("page", 1)

        def body():
            result = admin.list_audit(request.user, organization, filters=filters, page=page)
            return AdminAuditPage(result).data

        return self.run(body)


class OrganizationSettings(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    description = serializers.CharField(allow_blank=True)
    timezone = serializers.CharField()


class OrganizationSettingsInput(serializers.Serializer):
    name = serializers.CharField(max_length=200, required=False)
    description = serializers.CharField(max_length=2000, required=False, allow_blank=True)
    timezone = serializers.CharField(max_length=64, required=False)


class OrganizationSettingsView(AdminView):
    @extend_schema(responses=OrganizationSettings)
    def get(self, request):
        organization = self.organization(request)
        return self.run(admin.organization_settings, request.user, organization)

    @extend_schema(request=OrganizationSettingsInput, responses=OrganizationSettings)
    def patch(self, request):
        organization = self.organization(request)
        values = _validated(OrganizationSettingsInput, request, partial=True)
        return self.run(admin.update_organization_settings, request.user, organization, values)


class ProtocolEntitlement(serializers.Serializer):
    protocol = serializers.CharField()
    feature = serializers.CharField()
    licensed = serializers.BooleanField()
    selected = serializers.BooleanField()
    active = serializers.BooleanField()


class TenantEntitlements(serializers.Serializer):
    license_state = serializers.ChoiceField(choices=LICENSE_STATES)
    expires_at = serializers.DateTimeField(allow_null=True)
    grace_days = serializers.IntegerField()
    permitted_operations = serializers.ListField(child=serializers.ChoiceField(choices=OPERATIONS))
    protocols = ProtocolEntitlement(many=True)


class EntitlementsView(AdminView):
    release_setting = "TENANT_ENTITLEMENTS_API_ENABLED"

    @extend_schema(responses=TenantEntitlements)
    def get(self, request):
        organization = self.organization(request)
        response = self.run(tenant_entitlements, request.user, organization)
        response.data = TenantEntitlements(response.data).data
        return response


def _validated(serializer_class, request, *, partial=False):
    serializer = serializer_class(data=request.data, partial=partial)
    serializer.is_valid(raise_exception=True)
    unknown = set(request.data) - set(serializer_class().fields)
    if unknown:
        raise ValidationError({"detail": f"Unknown fields: {', '.join(sorted(unknown))}"})
    values = dict(serializer.validated_data)
    if "scope" in values:
        values["scope"] = dict(values["scope"])
    return values


urlpatterns = [
    path("admin/permissions/", PermissionsView.as_view(), name="admin-permissions"),
    path("admin/roles/", RolesView.as_view(), name="admin-roles"),
    path("admin/roles/<uuid:role_id>/", RoleView.as_view(), name="admin-role"),
    path("admin/memberships/", MembershipsView.as_view(), name="admin-memberships"),
    path(
        "admin/memberships/<uuid:membership_id>/",
        MembershipView.as_view(),
        name="admin-membership",
    ),
    path(
        "admin/memberships/<uuid:membership_id>/revoke/",
        MembershipRevokeView.as_view(),
        name="admin-membership-revoke",
    ),
    path("admin/audit/", AuditView.as_view(), name="admin-audit"),
    path("admin/organization/", OrganizationSettingsView.as_view(), name="admin-organization"),
    path("admin/entitlements/", EntitlementsView.as_view(), name="admin-entitlements"),
]
