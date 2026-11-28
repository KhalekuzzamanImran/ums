from api.tenant import resolve_tenant
from apps.organizations.services.access import PermissionService
from rest_framework.permissions import BasePermission


class HasTenantContext(BasePermission):
    def has_permission(self, request, view):
        resolve_tenant(request)
        return True


class HasActionPermission(BasePermission):
    def has_permission(self, request, view):
        mapping = getattr(view, "required_permissions", {})
        permission = mapping.get(getattr(view, "action", request.method.lower()))
        if permission is None:
            return True
        organization = getattr(request, "organization", None)
        if organization is None:
            organization, _ = resolve_tenant(request)
        return PermissionService.has_permission(
            request.user,
            organization,
            permission,
            site=getattr(request, "site_context", None),
        )
