from django.contrib import admin

from .models import AuditEvent


@admin.register(AuditEvent)
class AuditEventAdmin(admin.ModelAdmin):
    list_display = (
        "occurred_at",
        "organization",
        "category",
        "action",
        "outcome",
        "actor_identifier",
        "object_type",
        "object_id",
    )
    list_filter = ("category", "action", "outcome", "organization")
    search_fields = ("actor_identifier", "object_type", "object_id", "object_repr", "message")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
