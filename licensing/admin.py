from django.contrib import admin

from .models import Customer, EntitlementPlan, Installation, Issuance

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
