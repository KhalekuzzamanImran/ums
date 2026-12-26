from django.contrib import admin

from .models import Location, Organization, OrganizationMembership, OrganizationUnit, Role, Site


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    readonly_fields = ("tenant",)


class FixedHierarchyAdmin(admin.ModelAdmin):
    hierarchy_fields = ()

    def get_readonly_fields(self, request, obj=None):
        return self.hierarchy_fields if obj else ()


@admin.register(OrganizationUnit)
class OrganizationUnitAdmin(FixedHierarchyAdmin):
    hierarchy_fields = ("organization", "parent_unit", "type")


@admin.register(Site)
class SiteAdmin(FixedHierarchyAdmin):
    hierarchy_fields = ("organization", "concern")


@admin.register(Location)
class LocationAdmin(FixedHierarchyAdmin):
    hierarchy_fields = ("site", "parent_location")


admin.site.register(Role)
admin.site.register(OrganizationMembership)
