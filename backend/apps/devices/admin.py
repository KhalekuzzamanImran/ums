from django.contrib import admin

from .models import (
    Device,
    DeviceEndpoint,
    Gateway,
    ModbusTcpEndpointConfig,
    MqttEndpointConfig,
    SnmpEndpointConfig,
)

for model in (
    Device,
    DeviceEndpoint,
    Gateway,
    SnmpEndpointConfig,
    ModbusTcpEndpointConfig,
    MqttEndpointConfig,
):
    admin.site.register(model)
