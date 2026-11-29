from config.admin import ReadOnlyModelAdmin
from django.contrib import admin

from .models import MaintenancePlan, WorkOrder, WorkOrderLog


@admin.register(MaintenancePlan)
class MaintenancePlanAdmin(ReadOnlyModelAdmin):
    list_display = ("code", "title", "asset", "next_due_at", "is_active")
    list_filter = ("is_active",)
    search_fields = ("code", "title")


@admin.register(WorkOrder)
class WorkOrderAdmin(ReadOnlyModelAdmin):
    list_display = ("title", "organization", "asset", "status", "due_at")
    list_filter = ("status", "priority")
    search_fields = ("title",)


@admin.register(WorkOrderLog)
class WorkOrderLogAdmin(ReadOnlyModelAdmin):
    list_display = ("work_order", "action", "actor", "created_at")
    list_filter = ("action",)
