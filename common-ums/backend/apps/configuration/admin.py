from django.contrib import admin

from .models import (
    CollectionConfigurationRevision,
    CollectionProfile,
    CollectionProfileMetric,
    DeviceCollectionAssignment,
    EquipmentAsset,
    EquipmentMeasurementBinding,
    EquipmentTemplate,
    UtilitySystem,
)

for model in (
    CollectionProfile,
    CollectionProfileMetric,
    DeviceCollectionAssignment,
    CollectionConfigurationRevision,
):
    admin.site.register(model)


@admin.register(EquipmentTemplate)
class EquipmentTemplateAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "kind", "is_active")
    list_filter = ("kind", "is_active")
    search_fields = ("code", "name")


@admin.register(UtilitySystem, EquipmentAsset, EquipmentMeasurementBinding)
class EquipmentInventoryAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
