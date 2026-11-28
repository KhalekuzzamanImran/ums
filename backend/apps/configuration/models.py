from apps.catalog.models import DeviceType
from apps.common.models import ActiveModel, BaseModel
from apps.devices.models import Device
from apps.metrics.models import DeviceModelMetric
from apps.organizations.models import Organization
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
