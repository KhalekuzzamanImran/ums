from apps.alerts.models import AlertInstance
from apps.common.models import ActiveModel, BaseModel
from apps.credentials.models import CredentialProfile
from apps.organizations.models import Organization
from django.conf import settings
from django.db import models


class NotificationChannelType(models.TextChoices):
    WEB = "WEB", "In-application"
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


class ProviderDeliveryState(models.TextChoices):
    QUEUED = "QUEUED", "Queued"
    SUBMITTED = "SUBMITTED", "Submitted"
    ACCEPTED = "ACCEPTED", "Provider accepted"
    DELIVERED = "DELIVERED", "Delivered"
    FAILED = "FAILED", "Failed"
    UNKNOWN = "UNKNOWN", "Unknown"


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
    recipient_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT
    )
    route = models.ForeignKey("NotificationRoute", null=True, blank=True, on_delete=models.PROTECT)
    read_at = models.DateTimeField(null=True, blank=True)
    claim_id = models.UUIDField(null=True, blank=True)
    claim_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    provider_reference = models.CharField(max_length=160, blank=True)
    provider_state = models.CharField(
        max_length=16, choices=ProviderDeliveryState.choices, default=ProviderDeliveryState.QUEUED
    )
    provider_state_at = models.DateTimeField(null=True, blank=True)
    suppress_if_acknowledged = models.BooleanField(default=False)
    subject = models.TextField(blank=True)
    body = models.TextField(blank=True)
    scheduled_for = models.DateTimeField(db_index=True)
    attempt_count = models.PositiveIntegerField(default=0)
    sent_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)


class NotificationPreference(BaseModel):
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    web_enabled = models.BooleanField(default=True)
    email_enabled = models.BooleanField(default=False)
    sms_enabled = models.BooleanField(default=False)
    approved_sms_address = models.CharField(max_length=24, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("organization", "user"), name="uq_notify_org_user")
        ]


class NotificationRecipientGroup(ActiveModel):
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    name = models.CharField(max_length=100)
    members = models.ManyToManyField(settings.AUTH_USER_MODEL)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("organization", "name"), name="uq_notify_group_name")
        ]


class NotificationRoute(ActiveModel):
    channel = models.ForeignKey(NotificationChannel, on_delete=models.PROTECT)
    recipient_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT
    )
    recipient_group = models.ForeignKey(
        NotificationRecipientGroup, null=True, blank=True, on_delete=models.PROTECT
    )
    recipient_role = models.ForeignKey(
        "organizations.Role", null=True, blank=True, on_delete=models.PROTECT
    )
    location = models.ForeignKey(
        "organizations.Location", null=True, blank=True, on_delete=models.PROTECT
    )
    template = models.ForeignKey(
        NotificationTemplate, null=True, blank=True, on_delete=models.PROTECT
    )
    event_type = models.CharField(max_length=30)
    minimum_severity = models.CharField(max_length=20)
    site = models.ForeignKey("organizations.Site", null=True, blank=True, on_delete=models.PROTECT)
    device = models.ForeignKey("devices.Device", null=True, blank=True, on_delete=models.PROTECT)
    delay_seconds = models.PositiveIntegerField(default=0)
    suppress_if_acknowledged = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(
                        recipient_user__isnull=False,
                        recipient_group__isnull=True,
                        recipient_role__isnull=True,
                    )
                    | models.Q(
                        recipient_user__isnull=True,
                        recipient_group__isnull=False,
                        recipient_role__isnull=True,
                    )
                    | models.Q(
                        recipient_user__isnull=True,
                        recipient_group__isnull=True,
                        recipient_role__isnull=False,
                    )
                ),
                name="ck_notify_recipient_selector",
            ),
        ]


class NotificationAttempt(BaseModel):
    delivery = models.ForeignKey(
        NotificationDelivery, on_delete=models.PROTECT, related_name="attempts"
    )
    number = models.PositiveIntegerField()
    outcome = models.CharField(max_length=32, default="CLAIMED")
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("delivery", "number"), name="uq_notify_attempt")
        ]


class NotificationOccurrenceRouting(BaseModel):
    occurrence = models.OneToOneField(
        "alerts.AlertOccurrence", on_delete=models.PROTECT, related_name="notification_routing"
    )
    deliveries_created = models.PositiveIntegerField(default=0)
    outcome = models.CharField(max_length=20, default="ROUTED")


class NotificationProviderReceipt(BaseModel):
    channel = models.ForeignKey(NotificationChannel, on_delete=models.PROTECT)
    delivery = models.ForeignKey(
        NotificationDelivery, on_delete=models.PROTECT, related_name="provider_receipts"
    )
    receipt_id = models.CharField(max_length=160)
    payload_digest = models.CharField(max_length=64)
    provider_state = models.CharField(max_length=16, choices=ProviderDeliveryState.choices)
    occurred_at = models.DateTimeField()
    received_at = models.DateTimeField()
    applied = models.BooleanField(default=False)
    outcome = models.CharField(max_length=24)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("channel", "receipt_id"), name="uq_provider_receipt_channel_id"
            )
        ]
