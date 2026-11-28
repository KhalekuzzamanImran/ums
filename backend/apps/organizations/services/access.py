from collections import defaultdict
from dataclasses import dataclass

from apps.organizations.models import Location, OrganizationMembership
from django.db.models import F, Q
from django.utils import timezone


class PermissionService:
    @staticmethod
    def memberships(user, organization, site=None):
        now = timezone.now()
        qs = OrganizationMembership.objects.filter(
            Q(valid_from__isnull=True) | Q(valid_from__lte=now),
            Q(valid_to__isnull=True) | Q(valid_to__gt=now),
            Q(role__organization=organization) | Q(role__organization__isnull=True),
            Q(site__isnull=True) | Q(site__organization=organization, site__is_active=True),
            Q(organization=organization)
            | Q(
                organization__isnull=True,
                tenant_id=organization.tenant_id,
                tenant__isnull=False,
                role__organization__isnull=True,
                role__is_system=True,
            ),
            Q(organization_unit__isnull=True)
            | Q(organization_unit__organization=organization, organization_unit__is_active=True),
            Q(location__isnull=True)
            | Q(
                location__site__organization=organization,
                location__site__is_active=True,
                location__is_active=True,
            ),
            user=user,
            is_active=True,
            role__is_active=True,
        )
        if site is not None:
            qs = qs.filter(Q(site__isnull=True) | Q(site=site))
        return qs

    @classmethod
    def grants(cls, user, organization, permission, site=None):
        app_label, codename = permission.split(".", 1)
        return cls.memberships(user, organization, site).filter(
            role__permissions__content_type__app_label=app_label,
            role__permissions__codename=codename,
        )


def descendants(rows, roots):
    children = defaultdict(list)
    for pk, parent in rows:
        children[parent].append(pk)
    visited = set(roots)
    pending = list(visited)
    while pending:
        for child in children[pending.pop()]:
            if child not in visited:
                visited.add(child)
                pending.append(child)
    return visited


@dataclass
class ResourceScope:
    organization_wide: bool
    units: set[int]
    sites: set[int]
    locations: set[int]

    @classmethod
    def from_grants(cls, grants, organization):
        rows = list(grants.values_list("organization_unit_id", "site_id", "location_id"))
        if (None, None, None) in rows:
            return cls(True, set(), set(), set())
        units = {unit for unit, _, _ in rows if unit}
        sites = {site for _, site, _ in rows if site}
        locations = {location for _, _, location in rows if location}
        if units:
            units = descendants(
                organization.units.filter(is_active=True).values_list("pk", "parent_unit_id"),
                units,
            )
            sites.update(
                organization.sites.filter(concern_id__in=units, is_active=True).values_list(
                    "pk", flat=True
                )
            )
        if locations:
            locations = descendants(
                Location.objects.filter(
                    Q(parent_location__isnull=True) | Q(parent_location__site_id=F("site_id")),
                    site__organization=organization,
                    site__is_active=True,
                    is_active=True,
                ).values_list("pk", "parent_location_id"),
                locations,
            )
        return cls(False, units, sites, locations)

    def permits(self, *, unit=None, site=None, location=None):
        return (
            self.organization_wide
            or unit in self.units
            or site in self.sites
            or location in self.locations
        )

    def locations_filter(self, location_field):
        return Q(site_id__in=self.sites) | Q(**{f"{location_field}__in": self.locations})
