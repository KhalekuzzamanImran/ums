from django.contrib import admin

from .models import (
    AlertInstance,
    AlertOccurrence,
    AlertRule,
    MaintenanceScope,
    MaintenanceWindow,
    TrapEvent,
)

for model in (
    AlertRule,
    AlertInstance,
    AlertOccurrence,
    MaintenanceWindow,
    MaintenanceScope,
    TrapEvent,
):
    admin.site.register(model)
