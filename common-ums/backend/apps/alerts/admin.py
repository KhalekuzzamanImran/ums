from django.contrib import admin

from .models import (
    AlertInstance,
    AlertOccurrence,
    AlertRule,
    MaintenanceScope,
    MaintenanceWindow,
    MeasurementMonitor,
    TrapEvent,
)

for model in (
    AlertRule,
    AlertInstance,
    AlertOccurrence,
    MaintenanceWindow,
    MeasurementMonitor,
    MaintenanceScope,
    TrapEvent,
):
    admin.site.register(model)
