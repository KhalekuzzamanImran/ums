from django.contrib import admin

from .models import Location, Organization, OrganizationMembership, OrganizationUnit, Role, Site

admin.site.register(Organization)
admin.site.register(OrganizationUnit)
admin.site.register(Site)
admin.site.register(Location)
admin.site.register(Role)
admin.site.register(OrganizationMembership)
