from apps.alerts.models import AlertInstance
from apps.common.models import ActiveModel, BaseModel
from apps.credentials.models import CredentialProfile
from apps.organizations.models import Organization
from django.db import models


class NotificationChannelType(models.TextChoices):
    EMAIL = "EMAIL", "Email"
    SMS = "SMS", "SMS"
    WEBHOOK = "WEBHOOK", "Webhook"
    TEAMS = "TEAMS", "Teams"
    SLACK = "SLACK", "Slack"


class DeliveryStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    SENDING = "SENDING", "Sending"
    SENT = "SENT", "Sent"
    FAILED = "FAILED", "Failed"
    SUPPRESSED = "SUPPRESSED", "Suppressed"


class NotificationChannel(ActiveModel):
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="notification_channels"
    )
    code = models.CharField(max_length=100)
    name = models.CharField(max_length=150)
    channel_type = models.CharField(max_length=30, choices=NotificationChannelType.choices)
    credential = models.ForeignKey(
        CredentialProfile,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="notification_channels",
    )
    configuration = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "code"], name="uq_notification_channel")
        ]


class NotificationTemplate(ActiveModel):
    organization = models.ForeignKey(
        Organization,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="notification_templates",
    )
    code = models.CharField(max_length=100)
    event_type = models.CharField(max_length=30)
    subject_template = models.TextField(blank=True)
    body_template = models.TextField()


class NotificationPolicy(ActiveModel):
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="notification_policies"
    )
    name = models.CharField(max_length=150)
    minimum_severity = models.CharField(max_length=20, default="WARNING")
    notify_on_open = models.BooleanField(default=True)
    notify_on_repeat = models.BooleanField(default=False)
    notify_on_acknowledge = models.BooleanField(default=False)
    notify_on_resolve = models.BooleanField(default=True)
    repeat_interval_seconds = models.PositiveIntegerField(null=True, blank=True)


class NotificationPolicyChannel(BaseModel):
    policy = models.ForeignKey(
        NotificationPolicy, on_delete=models.CASCADE, related_name="channel_links"
    )
    channel = models.ForeignKey(
        NotificationChannel, on_delete=models.PROTECT, related_name="policy_links"
    )
    template = models.ForeignKey(
        NotificationTemplate,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="policy_links",
    )
    order = models.PositiveIntegerField(default=100)
    delay_seconds = models.PositiveIntegerField(default=0)


class NotificationDelivery(BaseModel):
    alert = models.ForeignKey(
        AlertInstance, on_delete=models.CASCADE, related_name="notification_deliveries"
    )
    channel = models.ForeignKey(
        NotificationChannel, on_delete=models.PROTECT, related_name="deliveries"
    )
    event_type = models.CharField(max_length=30)
    status = models.CharField(
        max_length=20, choices=DeliveryStatus.choices, default=DeliveryStatus.PENDING, db_index=True
    )
    idempotency_key = models.CharField(max_length=64, unique=True)
    recipient = models.CharField(max_length=500, blank=True)
    subject = models.TextField(blank=True)
    body = models.TextField(blank=True)
    scheduled_for = models.DateTimeField(db_index=True)
    attempt_count = models.PositiveIntegerField(default=0)
    sent_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
