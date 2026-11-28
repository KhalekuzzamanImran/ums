from django.contrib import admin

from .models import (
    NotificationChannel,
    NotificationDelivery,
    NotificationPolicy,
    NotificationPolicyChannel,
    NotificationTemplate,
)

for model in (
    NotificationChannel,
    NotificationTemplate,
    NotificationPolicy,
    NotificationPolicyChannel,
    NotificationDelivery,
):
    admin.site.register(model)
