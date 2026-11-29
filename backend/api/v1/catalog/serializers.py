from apps.catalog.models import DeviceModel, DeviceType, Manufacturer, Unit, Utility
from apps.protocols.models import ProtocolCapability
from rest_framework import serializers

V1_PROTOCOL_CHOICES = (
    ("SNMP", "SNMP"),
    ("MODBUS_TCP", "Modbus TCP"),
    ("MQTT", "MQTT"),
    ("BACNET_IP", "BACnet/IP"),
)


class UtilitySerializer(serializers.ModelSerializer):
    class Meta:
        model = Utility
        fields = ("public_id", "code", "name", "description", "is_active")


class UnitSerializer(serializers.ModelSerializer):
    class Meta:
        model = Unit
        fields = ("public_id", "code", "name", "symbol", "dimension", "is_active")


class ManufacturerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Manufacturer
        fields = ("public_id", "code", "name", "website", "is_active")


class DeviceTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = DeviceType
        fields = ("public_id", "code", "name", "description", "is_active")


class DeviceModelSerializer(serializers.ModelSerializer):
    manufacturer_name = serializers.CharField(source="manufacturer.name", read_only=True)
    device_type_name = serializers.CharField(source="device_type.name", read_only=True)

    class Meta:
        model = DeviceModel
        fields = (
            "public_id",
            "manufacturer",
            "manufacturer_name",
            "device_type",
            "device_type_name",
            "name",
            "model_number",
            "description",
            "metadata",
            "is_active",
        )


class ProtocolCapabilitySerializer(serializers.ModelSerializer):
    protocol = serializers.ChoiceField(choices=V1_PROTOCOL_CHOICES)

    class Meta:
        model = ProtocolCapability
        fields = (
            "public_id",
            "device_model",
            "protocol",
            "can_poll",
            "can_subscribe",
            "can_receive_events",
            "metadata",
            "is_active",
        )
