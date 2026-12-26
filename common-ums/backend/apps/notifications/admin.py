from config.admin import ReadOnlyModelAdmin
from django.contrib import admin

from .models import (
    NotificationAttempt,
    NotificationChannel,
    NotificationDelivery,
    NotificationOccurrenceRouting,
    NotificationPolicy,
    NotificationPolicyChannel,
    NotificationPreference,
    NotificationRecipientGroup,
    NotificationRoute,
    NotificationTemplate,
)

for model in (
    NotificationChannel,
    NotificationTemplate,
    NotificationPolicy,
    NotificationPolicyChannel,
    NotificationPreference,
    NotificationRecipientGroup,
    NotificationRoute,
):
    admin.site.register(model)


@admin.register(NotificationDelivery)
class NotificationDeliveryAdmin(ReadOnlyModelAdmin):
    list_display = ("public_id", "channel", "status", "attempt_count")
    list_filter = ("status", "channel__channel_type", "channel__organization")
    search_fields = ("public_id",)


@admin.register(NotificationAttempt)
class NotificationAttemptAdmin(ReadOnlyModelAdmin):
    list_display = ("delivery", "number", "outcome", "finished_at")
    list_filter = ("outcome",)


admin.site.register(NotificationOccurrenceRouting, ReadOnlyModelAdmin)
