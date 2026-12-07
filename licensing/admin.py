from django.contrib import admin

from .models import (
    ActivationRecord,
    ApiCredential,
    AuditEvent,
    Customer,
    EntitlementPlan,
    Installation,
    Issuance,
)

admin.site.register([Customer, EntitlementPlan, Installation])


@admin.register(Issuance)
class IssuanceAdmin(admin.ModelAdmin):
    list_display = ("installation", "sequence", "key_id", "operator", "created_at")
    exclude = ("payload", "signature")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ActivationRecord)
class ActivationRecordAdmin(ReadOnlyAdmin):
    list_display = ("created_at", "operation", "installation", "outcome", "operator")
    list_filter = ("outcome", "operation")


@admin.register(AuditEvent)
class AuditEventAdmin(ReadOnlyAdmin):
    list_display = ("created_at", "action", "target", "actor")
    list_filter = ("action",)


@admin.register(ApiCredential)
class ApiCredentialAdmin(admin.ModelAdmin):
    # Credentials are created with `manage.py create_api_credential`; admins may only revoke.
    list_display = ("name", "operator", "active", "created_at", "last_used_at")
    fields = ("name", "operator", "active", "created_at", "last_used_at")
    readonly_fields = ("name", "operator", "created_at", "last_used_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
