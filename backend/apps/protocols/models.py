from apps.catalog.models import DeviceModel
from apps.common.models import ActiveModel
from django.db import models


class ProtocolCode(models.TextChoices):
    SNMP = "SNMP", "SNMP"
    SNMP_TRAP = "SNMP_TRAP", "SNMP trap"
    MODBUS_TCP = "MODBUS_TCP", "Modbus TCP"
    MODBUS_RTU = "MODBUS_RTU", "Modbus RTU"
    MODBUS_RTU_TCP = "MODBUS_RTU_TCP", "Modbus RTU over TCP"
    MQTT = "MQTT", "MQTT"
    BACNET_IP = "BACNET_IP", "BACnet/IP"


class ProtocolCapability(ActiveModel):
    device_model = models.ForeignKey(
        DeviceModel, on_delete=models.CASCADE, related_name="protocol_capabilities"
    )
    protocol = models.CharField(max_length=30, choices=ProtocolCode.choices)
    can_poll = models.BooleanField(default=True)
    can_subscribe = models.BooleanField(default=False)
    can_receive_events = models.BooleanField(default=False)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["device_model", "protocol"], name="uq_model_protocol")
        ]
