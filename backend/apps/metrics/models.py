from apps.catalog.models import DeviceModel, Unit
from apps.common.models import ActiveModel
from django.core.exceptions import ValidationError
from django.db import models


class MetricSemantic(models.TextChoices):
    GAUGE = "GAUGE", "Gauge"
    COUNTER = "COUNTER", "Counter"
    INCREMENTAL = "INCREMENTAL", "Interval increment"
    STATE = "STATE", "State"


class MetricValueType(models.TextChoices):
    NUMERIC = "NUMERIC", "Numeric"
    STATE = "STATE", "State"


class MetricGroup(ActiveModel):
    code = models.CharField(max_length=80, unique=True)
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)


class Metric(ActiveModel):
    group = models.ForeignKey(
        MetricGroup, null=True, blank=True, on_delete=models.PROTECT, related_name="metrics"
    )
    code = models.CharField(max_length=100, unique=True)
    name = models.CharField(max_length=180)
    semantic = models.CharField(max_length=20, choices=MetricSemantic.choices)
    value_type = models.CharField(max_length=20, choices=MetricValueType.choices)
    canonical_unit = models.ForeignKey(
        Unit, null=True, blank=True, on_delete=models.PROTECT, related_name="metrics"
    )
    description = models.TextField(blank=True)


class DeviceModelMetric(ActiveModel):
    device_model = models.ForeignKey(
        DeviceModel, on_delete=models.CASCADE, related_name="model_metrics"
    )
    metric = models.ForeignKey(
        Metric, on_delete=models.PROTECT, related_name="device_model_metrics"
    )
    display_name = models.CharField(max_length=180, blank=True)
    sort_order = models.PositiveIntegerField(default=100)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["device_model", "metric"], name="uq_model_metric")
        ]
        ordering = ["sort_order", "id"]


class SnmpMetricMapping(ActiveModel):
    device_model_metric = models.ForeignKey(
        DeviceModelMetric, on_delete=models.CASCADE, related_name="snmp_mappings"
    )
    oid = models.CharField(max_length=255)
    priority = models.PositiveSmallIntegerField(default=100)
    data_type = models.CharField(max_length=40, default="AUTO")
    scale = models.DecimalField(max_digits=24, decimal_places=12, null=True, blank=True)
    offset = models.DecimalField(max_digits=24, decimal_places=12, null=True, blank=True)
    state_map = models.JSONField(default=dict, blank=True)

    class Meta:
        indexes = [models.Index(fields=["device_model_metric", "priority", "is_active"])]


class ModbusMetricMapping(ActiveModel):
    device_model_metric = models.ForeignKey(
        DeviceModelMetric, on_delete=models.CASCADE, related_name="modbus_mappings"
    )
    function_code = models.PositiveSmallIntegerField(default=3)
    address = models.PositiveIntegerField()
    register_count = models.PositiveSmallIntegerField(default=1)
    data_type = models.CharField(max_length=20, default="UINT16")
    byte_order = models.CharField(max_length=10, default="BIG")
    word_order = models.CharField(max_length=10, default="BIG")
    scale = models.DecimalField(max_digits=24, decimal_places=12, null=True, blank=True)
    offset = models.DecimalField(max_digits=24, decimal_places=12, null=True, blank=True)
    priority = models.PositiveSmallIntegerField(default=100)

    def clean(self):
        if self.function_code not in {3, 4}:
            raise ValidationError(
                {"function_code": "Only holding/input register reads are supported."}
            )


class MqttMetricMapping(ActiveModel):
    device_model_metric = models.ForeignKey(
        DeviceModelMetric, on_delete=models.CASCADE, related_name="mqtt_mappings"
    )
    topic_filter = models.CharField(max_length=512)
    payload_type = models.CharField(max_length=30, default="JSON")
    value_path = models.CharField(max_length=255)
    timestamp_path = models.CharField(max_length=255, blank=True)
    quality_path = models.CharField(max_length=255, blank=True)
    scale = models.DecimalField(max_digits=24, decimal_places=12, null=True, blank=True)
    offset = models.DecimalField(max_digits=24, decimal_places=12, null=True, blank=True)
