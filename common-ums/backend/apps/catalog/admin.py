from django.contrib import admin

from .models import DeviceModel, DeviceType, Manufacturer, Unit, Utility

for model in (Utility, Unit, Manufacturer, DeviceType, DeviceModel):
    admin.site.register(model)
