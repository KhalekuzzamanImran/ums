from apps.organizations.models import OrganizationMembership
from django.db.models import Q
from django.utils import timezone


class PermissionService:
    @staticmethod
    def memberships(user, organization, site=None):
        now = timezone.now()
        qs = OrganizationMembership.objects.filter(
            user=user, organization=organization, is_active=True
        ).filter(
            Q(valid_from__isnull=True) | Q(valid_from__lte=now),
            Q(valid_to__isnull=True) | Q(valid_to__gt=now),
        )
        if site is not None:
            qs = qs.filter(Q(site__isnull=True) | Q(site=site))
        return qs.select_related("role", "site").prefetch_related("role__permissions")

    @classmethod
    def has_permission(cls, user, organization, permission, site=None):
        if user.is_superuser:
            return True
        app_label, codename = permission.split(".", 1)
        return (
            cls.memberships(user, organization, site)
            .filter(
                role__permissions__content_type__app_label=app_label,
                role__permissions__codename=codename,
            )
            .exists()
        )


class OrganizationAccessService:
    @staticmethod
    def accessible_site_ids(user, organization):
        memberships = PermissionService.memberships(user, organization)
        if memberships.filter(site__isnull=True).exists():
            return organization.sites.filter(is_active=True).values_list("id", flat=True)
        return memberships.exclude(site__isnull=True).values_list("site_id", flat=True)
