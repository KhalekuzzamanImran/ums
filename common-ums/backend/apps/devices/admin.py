from django.contrib import admin

from .models import (
    BacnetController,
    BacnetPoint,
    Device,
    DeviceEndpoint,
    Gateway,
    ModbusTcpEndpointConfig,
    MqttEndpointConfig,
    SnmpEndpointConfig,
)

for model in (
    BacnetController,
    BacnetPoint,
    Device,
    DeviceEndpoint,
    Gateway,
    SnmpEndpointConfig,
    ModbusTcpEndpointConfig,
    MqttEndpointConfig,
):
    admin.site.register(model)
