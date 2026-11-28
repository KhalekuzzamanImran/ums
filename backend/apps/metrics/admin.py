from django.contrib import admin

from .models import (
    DeviceModelMetric,
    Metric,
    MetricGroup,
    ModbusMetricMapping,
    MqttMetricMapping,
    SnmpMetricMapping,
)

for model in (
    MetricGroup,
    Metric,
    DeviceModelMetric,
    SnmpMetricMapping,
    ModbusMetricMapping,
    MqttMetricMapping,
):
    admin.site.register(model)
