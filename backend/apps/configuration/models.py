from apps.catalog.models import DeviceType
from apps.common.models import ActiveModel, BaseModel
from apps.configuration.measurement_roles import (
    validate_measurement_role,
    validate_measurement_roles,
)
from apps.devices.models import Device
from apps.metrics.models import DeviceModelMetric
from apps.organizations.models import Organization
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class CollectionProfile(ActiveModel):
    organization = models.ForeignKey(
        Organization,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="collection_profiles",
    )
    name = models.CharField(max_length=180)
    code = models.CharField(max_length=80)
    device_type = models.ForeignKey(
        DeviceType,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="collection_profiles",
    )
    interval_seconds = models.PositiveIntegerField(default=60)
    timeout_seconds = models.PositiveIntegerField(default=3)
    retry_count = models.PositiveSmallIntegerField(default=1)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "code"], name="uq_profile_org_code")
        ]


class CollectionProfileMetric(BaseModel):
    profile = models.ForeignKey(
        CollectionProfile, on_delete=models.CASCADE, related_name="profile_metrics"
    )
    device_model_metric = models.ForeignKey(
        DeviceModelMetric, on_delete=models.PROTECT, related_name="collection_profiles"
    )
    sort_order = models.PositiveIntegerField(default=100)
    is_enabled = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["profile", "device_model_metric"], name="uq_profile_metric"
            )
        ]


class DeviceCollectionAssignment(ActiveModel):
    device = models.OneToOneField(
        Device, on_delete=models.CASCADE, related_name="collection_assignment"
    )
    profile = models.ForeignKey(
        CollectionProfile, on_delete=models.PROTECT, related_name="device_assignments"
    )
    interval_override_seconds = models.PositiveIntegerField(null=True, blank=True)
    timeout_override_seconds = models.PositiveIntegerField(null=True, blank=True)
    retry_override_count = models.PositiveSmallIntegerField(null=True, blank=True)
    disabled_metric_ids = models.JSONField(default=list, blank=True)
    enabled_metric_ids = models.JSONField(default=list, blank=True)

    def clean(self):
        if self.profile.organization_id not in (None, self.device.organization_id):
            raise ValidationError(
                {"profile": "Collection profile is not available to this device organization."}
            )


class CollectionConfigurationRevision(BaseModel):
    device = models.ForeignKey(
        Device, on_delete=models.PROTECT, related_name="configuration_revisions"
    )
    revision = models.PositiveIntegerField()
    snapshot = models.JSONField()
    checksum = models.CharField(max_length=64)
    created_by = models.ForeignKey(
        "users.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="configuration_revisions",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["device", "revision"], name="uq_device_config_revision")
        ]
        ordering = ["-revision"]


class EquipmentKind(models.TextChoices):
    GAS_GENERATOR = "GAS_GENERATOR", "Gas generator"
    DIESEL_GENERATOR = "DIESEL_GENERATOR", "Diesel generator"
    STEAM_BOILER = "STEAM_BOILER", "Steam boiler"
    THERMAL_OIL_HEATER = "THERMAL_OIL_HEATER", "Thermal oil heater"
    INCINERATION_BOILER = "INCINERATION_BOILER", "Incineration boiler"
    ETP = "ETP", "Effluent treatment plant"
    WTP = "WTP", "Water treatment plant"
    STEAM_DISTRIBUTION = "STEAM_DISTRIBUTION", "Steam distribution"
    AIR_DISTRIBUTION = "AIR_DISTRIBUTION", "Compressed air distribution"
    CONVEYOR_OVEN = "CONVEYOR_OVEN", "Conveyor oven"
    BOX_OVEN = "BOX_OVEN", "Box oven"
    OTHER = "OTHER", "Other equipment"


class EquipmentTemplate(ActiveModel):
    code = models.CharField(max_length=80, unique=True)
    name = models.CharField(max_length=180)
    kind = models.CharField(max_length=30, choices=EquipmentKind.choices)
    device_model = models.ForeignKey("catalog.DeviceModel", on_delete=models.PROTECT)
    profile = models.ForeignKey(CollectionProfile, null=True, blank=True, on_delete=models.PROTECT)

    measurement_roles = models.JSONField(default=dict, blank=True)

    def clean(self):
        validate_measurement_roles(self.measurement_roles)
        if (
            self.pk
            and self.equipmentasset_set.exists()
            and (
                self.measurement_roles
                != type(self).objects.values_list("measurement_roles", flat=True).get(pk=self.pk)
            )
        ):
            raise ValidationError({"measurement_roles": "Create a new template for changed roles."})
        if (
            self.profile_id
            and self.device_model_id
            and (
                self.profile.organization_id is not None
                or self.profile.device_type_id not in (None, self.device_model.device_type_id)
            )
        ):
            raise ValidationError({"profile": "Use a shared profile for this device type."})


class UtilitySystem(ActiveModel):
    site = models.ForeignKey("organizations.Site", on_delete=models.PROTECT)
    location = models.ForeignKey(
        "organizations.Location", null=True, blank=True, on_delete=models.PROTECT
    )
    utility = models.ForeignKey("catalog.Utility", on_delete=models.PROTECT)
    code = models.CharField(max_length=80)
    name = models.CharField(max_length=180)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("site", "code"), name="uq_utility_system_site_code")
        ]

    def clean(self):
        if self.location_id and self.location.site_id != self.site_id:
            raise ValidationError({"location": "System location must belong to its site."})


class EquipmentAsset(ActiveModel):
    system = models.ForeignKey(UtilitySystem, on_delete=models.PROTECT, related_name="assets")
    template = models.ForeignKey(EquipmentTemplate, on_delete=models.PROTECT)
    device = models.OneToOneField(Device, on_delete=models.PROTECT, related_name="equipment_asset")

    def clean(self):
        if not (self.device_id and self.system_id and self.template_id):
            return
        if (
            self.device.site_id != self.system.site_id
            or self.device.organization_id != self.system.site.organization_id
            or (
                self.system.location_id is not None
                and self.system.location_id != self.device.location_id
            )
        ):
            raise ValidationError({"device": "Device is outside the system site or location."})
        if self.device.device_model_id != self.template.device_model_id:
            raise ValidationError({"template": "Template must match the device model."})


class EquipmentMeasurementBinding(BaseModel):
    asset = models.ForeignKey(
        EquipmentAsset, on_delete=models.PROTECT, related_name="role_bindings"
    )
    device = models.ForeignKey(Device, on_delete=models.PROTECT)
    measurement = models.ForeignKey(DeviceModelMetric, on_delete=models.PROTECT)
    role = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("asset", "role"), name="uq_equipment_asset_role"),
        ]

    def clean(self):
        if not (self.asset_id and self.device_id and self.measurement_id):
            return
        self.validate_for(self.asset)

    def validate_for(self, asset):
        system = asset.system
        rule = asset.template.measurement_roles.get(self.role)
        if rule is None:
            raise ValidationError({"role": "The template does not declare this role."})
        if (
            self.device.organization_id != system.site.organization_id
            or self.device.site_id != system.site_id
            or (system.location_id is not None and self.device.location_id != system.location_id)
            or (
                self.device.location_id is not None
                and self.device.location.site_id != system.site_id
            )
            or (self.device.location_id is not None and not self.device.location.is_active)
            or not self.device.is_active
        ):
            raise ValidationError({"device": "Measurement device is outside the equipment scope."})
        if (
            self.measurement.device_model_id != self.device.device_model_id
            or not self.measurement.is_active
        ):
            raise ValidationError(
                {"measurement": "Measurement must be active on that device model."}
            )
        validate_measurement_role(rule, self.measurement.metric)


class OnboardingRevision(BaseModel):
    """Immutable evidence of one applied onboarding manifest."""

    tenant = models.ForeignKey("tenancy.Tenant", on_delete=models.PROTECT)
    organization = models.ForeignKey("organizations.Organization", on_delete=models.PROTECT)
    version = models.PositiveIntegerField()
    schema = models.CharField(max_length=80)
    checksum = models.CharField(max_length=64)
    manifest = models.JSONField()
    references = models.JSONField(default=dict)
    actions = models.JSONField(default=list)
    applied_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "version"], name="uq_onboarding_organization_version"
            ),
            models.CheckConstraint(condition=models.Q(version__gt=0), name="ck_onboarding_version"),
        ]


class ElectricalNodeKind(models.TextChoices):
    GRID = "GRID", "Grid supply"
    GENERATOR = "GENERATOR", "Generator"
    SOLAR = "SOLAR", "Solar array"
    STORAGE = "STORAGE", "Energy storage"
    TRANSFORMER = "TRANSFORMER", "Transformer"
    MAIN_DISTRIBUTION = "MAIN_DISTRIBUTION", "Main distribution"
    DISTRIBUTION_BOARD = "DISTRIBUTION_BOARD", "Distribution board"
    FEEDER = "FEEDER", "Feeder"
    BUILDING = "BUILDING", "Building"
    LOAD = "LOAD", "Load"


class ElectricalNode(ActiveModel):
    """One configured element of a site's electrical single-line topology.

    Readings and operating states come only from the configured measurements; a node
    without them is drawn with an unknown state. Nothing is inferred from other meters.
    """

    site = models.ForeignKey(
        "organizations.Site", on_delete=models.PROTECT, related_name="electrical_nodes"
    )
    location = models.ForeignKey(
        "organizations.Location", null=True, blank=True, on_delete=models.PROTECT
    )
    code = models.CharField(max_length=80)
    name = models.CharField(max_length=180)
    kind = models.CharField(max_length=30, choices=ElectricalNodeKind.choices)
    device = models.ForeignKey(
        Device, null=True, blank=True, on_delete=models.PROTECT, related_name="electrical_nodes"
    )
    power_metric = models.ForeignKey(
        DeviceModelMetric, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    state_metric = models.ForeignKey(
        DeviceModelMetric, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    energized_values = models.JSONField(default=list, blank=True)
    de_energized_values = models.JSONField(default=list, blank=True)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("site", "code"), name="uq_electrical_node_site_code")
        ]


class ElectricalConnection(ActiveModel):
    """A configured, directed connection: power is delivered from upstream to downstream."""

    site = models.ForeignKey(
        "organizations.Site", on_delete=models.PROTECT, related_name="electrical_connections"
    )
    upstream = models.ForeignKey(
        ElectricalNode, on_delete=models.PROTECT, related_name="downstream_connections"
    )
    downstream = models.ForeignKey(
        ElectricalNode, on_delete=models.PROTECT, related_name="upstream_connections"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("upstream", "downstream"), name="uq_electrical_connection_pair"
            ),
            models.CheckConstraint(
                condition=~models.Q(upstream=models.F("downstream")),
                name="ck_electrical_connection_not_self",
            ),
        ]
