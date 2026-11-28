from django.contrib import admin

from .models import (
    CollectionConfigurationRevision,
    CollectionProfile,
    CollectionProfileMetric,
    DeviceCollectionAssignment,
)

for model in (
    CollectionProfile,
    CollectionProfileMetric,
    DeviceCollectionAssignment,
    CollectionConfigurationRevision,
):
    admin.site.register(model)
