from decimal import Decimal

from apps.catalog.models import DeviceModel
from apps.common.models import ActiveModel, BaseModel
from apps.credentials.models import CredentialProfile
from apps.organizations.models import Location, Organization, Site
from apps.protocols.models import ProtocolCode
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q


class DeviceStatus(models.TextChoices):
    UNKNOWN = "UNKNOWN", "Unknown"
    ACTIVE = "ACTIVE", "Active"
    MAINTENANCE = "MAINTENANCE", "Maintenance"
    RETIRED = "RETIRED", "Retired"


class Gateway(ActiveModel):
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="gateways"
    )
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="gateways")
    name = models.CharField(max_length=150)
    code = models.CharField(max_length=80)
    max_concurrency = models.PositiveSmallIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "code"], name="uq_gateway_org_code")
        ]

    def clean(self):
        if self.site.organization_id != self.organization_id:
            raise ValidationError({"site": "Gateway site must belong to organization."})


class Device(ActiveModel):
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name="devices")
    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="devices")
    location = models.ForeignKey(
        Location, null=True, blank=True, on_delete=models.PROTECT, related_name="devices"
    )
    device_model = models.ForeignKey(DeviceModel, on_delete=models.PROTECT, related_name="devices")
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=80)
    hostname = models.CharField(max_length=255, blank=True)
    serial_number = models.CharField(max_length=150, blank=True)
    asset_tag = models.CharField(max_length=150, blank=True)
    installed_at = models.DateField(null=True, blank=True)
    last_seen_at = models.DateTimeField(null=True, blank=True, db_index=True)
    status = models.CharField(
        max_length=20, choices=DeviceStatus.choices, default=DeviceStatus.UNKNOWN, db_index=True
    )
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "code"], name="uq_device_org_code")
        ]
        indexes = [models.Index(fields=["organization", "site", "is_active"])]

    def clean(self):
        if self.site.organization_id != self.organization_id:
            raise ValidationError({"site": "Device site must belong to organization."})
        if self.location_id and self.location.site_id != self.site_id:
            raise ValidationError({"location": "Device location must belong to selected site."})

    def save(self, *args, **kwargs):
        self.code = self.code.strip().upper()
        self.full_clean()
        return super().save(*args, **kwargs)


class DeviceEndpoint(ActiveModel):
    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="endpoints")
    protocol = models.CharField(max_length=30, choices=ProtocolCode.choices, db_index=True)
    address = models.CharField(max_length=255)
    port = models.PositiveIntegerField()
    gateway = models.ForeignKey(
        Gateway, null=True, blank=True, on_delete=models.PROTECT, related_name="endpoints"
    )
    credential = models.ForeignKey(
        CredentialProfile, null=True, blank=True, on_delete=models.PROTECT, related_name="endpoints"
    )
    is_primary = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["device", "protocol", "address", "port"], name="uq_device_endpoint"
            )
        ]

    def clean(self):
        if self.gateway_id and self.gateway.organization_id != self.device.organization_id:
            raise ValidationError({"gateway": "Gateway must belong to the device organization."})
        if self.credential_id and self.credential.organization_id != self.device.organization_id:
            raise ValidationError(
                {"credential": "Credential must belong to the device organization."}
            )


class SnmpEndpointConfig(models.Model):
    endpoint = models.OneToOneField(
        DeviceEndpoint, on_delete=models.CASCADE, primary_key=True, related_name="snmp_config"
    )
    version = models.CharField(max_length=10, default="2c")
    timeout_seconds = models.DecimalField(max_digits=6, decimal_places=2, default=3)
    retries = models.PositiveSmallIntegerField(default=0)
    max_oids_per_request = models.PositiveSmallIntegerField(default=20)
    context_name = models.CharField(max_length=128, blank=True)


class SnmpTrapEndpointConfig(models.Model):
    endpoint = models.OneToOneField(
        DeviceEndpoint, on_delete=models.CASCADE, primary_key=True, related_name="snmp_trap_config"
    )
    version = models.CharField(max_length=2, default="3")
    receiver = models.CharField(max_length=64)
    notifications = models.JSONField()


class ModbusTcpEndpointConfig(models.Model):
    endpoint = models.OneToOneField(
        DeviceEndpoint, on_delete=models.CASCADE, primary_key=True, related_name="modbus_config"
    )
    unit_id = models.PositiveSmallIntegerField(default=1)
    timeout_seconds = models.DecimalField(max_digits=6, decimal_places=2, default=3)
    max_registers_per_request = models.PositiveSmallIntegerField(default=120)


class ModbusRtuEndpointConfig(models.Model):
    endpoint = models.OneToOneField(
        DeviceEndpoint, on_delete=models.CASCADE, primary_key=True, related_name="modbus_rtu_config"
    )
    unit_id = models.PositiveSmallIntegerField()
    timeout_seconds = models.PositiveSmallIntegerField()
    max_registers_per_request = models.PositiveSmallIntegerField()
    baud_rate = models.PositiveIntegerField(null=True)
    parity = models.CharField(max_length=4, blank=True)
    stop_bits = models.PositiveSmallIntegerField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    unit_id__range=(1, 247),
                    timeout_seconds__range=(1, 60),
                    max_registers_per_request__range=(1, 125),
                ),
                name="ck_modbus_rtu_read_options",
            ),
            models.CheckConstraint(
                condition=(
                    Q(baud_rate__isnull=True, parity="", stop_bits__isnull=True)
                    | (
                        Q(baud_rate__isnull=False, baud_rate__gt=0, stop_bits__isnull=False)
                        & (
                            Q(parity="none", stop_bits=2)
                            | Q(parity__in=("even", "odd"), stop_bits=1)
                        )
                    )
                ),
                name="ck_modbus_rtu_serial_options",
            ),
        ]


class MqttEndpointConfig(models.Model):
    endpoint = models.OneToOneField(
        DeviceEndpoint, on_delete=models.CASCADE, primary_key=True, related_name="mqtt_config"
    )
    client_id = models.CharField(max_length=150, blank=True)
    tls_enabled = models.BooleanField(default=False)
    keepalive_seconds = models.PositiveIntegerField(default=60)
    clean_session = models.BooleanField(default=False)
    delivery = models.JSONField(default=dict, blank=True)


MAX_INSTANCE = 4194302


class BacnetController(BaseModel):
    endpoint = models.OneToOneField("devices.DeviceEndpoint", on_delete=models.CASCADE)
    host = models.GenericIPAddressField(protocol="IPv4")
    port = models.PositiveIntegerField(
        default=47808, validators=[MinValueValidator(1), MaxValueValidator(65535)]
    )
    device_instance = models.PositiveIntegerField(validators=[MaxValueValidator(MAX_INSTANCE)])
    network_number = models.PositiveSmallIntegerField(
        default=0, validators=[MaxValueValidator(65534)]
    )
    timeout_ms = models.PositiveIntegerField(default=3000, validators=[MinValueValidator(1)])
    interval_seconds = models.PositiveIntegerField(default=60, validators=[MinValueValidator(1)])
    retries = models.PositiveSmallIntegerField(default=1)
    bulk_read = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    port__range=(1, 65535),
                    device_instance__lte=MAX_INSTANCE,
                    network_number__lte=65534,
                    timeout_ms__gt=0,
                    interval_seconds__gt=0,
                ),
                name="ck_bacnet_controller_ranges",
            )
        ]

    def clean(self):
        if self.endpoint_id and (
            self.endpoint.protocol != "BACNET_IP"
            or not self.endpoint.device.organization.tenant_id
            or self.endpoint.device.site.organization_id != self.endpoint.device.organization_id
        ):
            raise ValidationError({"endpoint": "A tenant-owned BACnet/IP endpoint is required."})


class BacnetPoint(ActiveModel):
    controller = models.ForeignKey(
        BacnetController, on_delete=models.CASCADE, related_name="points"
    )
    object_type = models.PositiveSmallIntegerField(validators=[MaxValueValidator(1023)])
    object_instance = models.PositiveIntegerField(validators=[MaxValueValidator(MAX_INSTANCE)])
    property_identifier = models.PositiveIntegerField(validators=[MaxValueValidator(4194303)])
    name = models.CharField(max_length=200)
    unit = models.ForeignKey("catalog.Unit", null=True, blank=True, on_delete=models.PROTECT)
    metric = models.ForeignKey(
        "metrics.DeviceModelMetric", null=True, blank=True, on_delete=models.PROTECT
    )
    location = models.ForeignKey(
        "organizations.Location", null=True, blank=True, on_delete=models.PROTECT
    )
    scale = models.DecimalField(max_digits=16, decimal_places=8, default=Decimal("1"))
    offset = models.DecimalField(max_digits=16, decimal_places=8, default=Decimal("0"))

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["controller", "object_type", "object_instance", "property_identifier"],
                name="uq_bacnet_point_identifier",
            ),
            models.CheckConstraint(
                condition=Q(
                    object_type__lte=1023,
                    object_instance__lte=MAX_INSTANCE,
                    property_identifier__lte=4194303,
                ),
                name="ck_bacnet_point_ranges",
            ),
        ]

    def clean(self):
        if not self.controller_id:
            return
        device = self.controller.endpoint.device
        if self.metric_id and self.metric.device_model_id != device.device_model_id:
            raise ValidationError(
                {"metric": "Metric must be defined for the controller's device model."}
            )
        if self.location_id and self.location.site_id != device.site_id:
            raise ValidationError(
                {"location": "Point location must belong to the controller's site."}
            )
