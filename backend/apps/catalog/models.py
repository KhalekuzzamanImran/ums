from apps.common.models import ActiveModel
from django.db import models


class Utility(ActiveModel):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)

    def save(self, *args, **kwargs):
        self.code = self.code.strip().upper()
        return super().save(*args, **kwargs)


class Unit(ActiveModel):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=100)
    symbol = models.CharField(max_length=30)
    dimension = models.CharField(max_length=50, blank=True)


class Manufacturer(ActiveModel):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=150)
    website = models.URLField(blank=True)


class DeviceType(ActiveModel):
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)


class DeviceModel(ActiveModel):
    manufacturer = models.ForeignKey(
        Manufacturer, on_delete=models.PROTECT, related_name="device_models"
    )
    device_type = models.ForeignKey(
        DeviceType, on_delete=models.PROTECT, related_name="device_models"
    )
    name = models.CharField(max_length=200)
    model_number = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["manufacturer", "model_number"], name="uq_model_manufacturer_number"
            )
        ]
        indexes = [models.Index(fields=["device_type", "is_active"])]

    def __str__(self):
        return f"{self.manufacturer.name} {self.model_number}"
