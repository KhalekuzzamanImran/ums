from apps.capabilities.models import ProductFeature, ProductModule, TenantCapabilityConfiguration
from django.contrib import admin


class CatalogReadAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(
    (ProductModule, ProductFeature, TenantCapabilityConfiguration), CatalogReadAdmin
)
