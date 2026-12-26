from collections.abc import Mapping

from api.organization_scope import resolve_organization_scope
from apps.organizations.services.access import PermissionService, ResourceScope
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission


class HasOrganizationContext(BasePermission):
    def has_permission(self, request, view):
        resolve_organization_scope(request)
        return True


class HasActionPermission(BasePermission):
    def has_permission(self, request, view):
        mapping = getattr(view, "required_permissions", {})
        action = getattr(view, "action", None)
        if not action or not isinstance(mapping, Mapping):
            raise PermissionDenied("This action has no configured permission.")
        permission = mapping.get(action)
        if not isinstance(permission, str) or permission.count(".") != 1:
            raise PermissionDenied("This action has no configured permission.")
        organization = getattr(request, "organization", None)
        if organization is None:
            organization, _ = resolve_organization_scope(request)
        grants = PermissionService.grants(
            request.user, organization, permission, site=request.site_context
        )
        if request.location_context is not None and not getattr(view, "supports_location", False):
            return False
        request.resource_scope = ResourceScope.from_grants(grants, organization)
        scope = request.resource_scope
        return bool(scope.organization_wide or scope.units or scope.sites or scope.locations)


def allows_target(request, *, unit=None, site=None, location=None):
    if request.site_context and site != request.site_context.pk:
        return False
    if request.location_context and location != request.location_context.pk:
        return False
    return request.resource_scope.permits(unit=unit, site=site, location=location)
