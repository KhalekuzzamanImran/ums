from django.conf import settings
from django.db import models


CODE_PATTERN = r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$"


class Customer(models.Model):
    name = models.CharField(max_length=200)
    active = models.BooleanField(default=True)
    contact_email = models.EmailField(blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    def __str__(self):
        return self.name


class Installation(models.Model):
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT)
    installation_id = models.UUIDField()
    tenant_id = models.UUIDField()
    active = models.BooleanField(default=True)
    label = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    def __str__(self):
        return self.label or f"{self.installation_id} / {self.tenant_id}"

    class Meta:
        constraints = [models.UniqueConstraint(fields=["installation_id", "tenant_id"], name="unique_binding")]


class ProductModule(models.Model):
    """A licensable Common UMS module code, as published in the backend capability catalog."""

    code = models.CharField(max_length=80, unique=True)
    label = models.CharField(max_length=200)
    active = models.BooleanField(default=True)

    def __str__(self):
        return self.code


class ProductFeature(models.Model):
    code = models.CharField(max_length=120, unique=True)
    label = models.CharField(max_length=200)
    module = models.ForeignKey(ProductModule, on_delete=models.PROTECT, related_name="features")
    active = models.BooleanField(default=True)

    def __str__(self):
        return self.code


class EntitlementPlan(models.Model):
    name = models.CharField(max_length=200)
    modules = models.JSONField(default=list)
    features = models.JSONField(default=list)
    device_capacity = models.PositiveIntegerField()
    collector_capacity = models.PositiveIntegerField()
    description = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class Issuance(models.Model):
    installation = models.ForeignKey(Installation, on_delete=models.PROTECT)
    plan = models.ForeignKey(EntitlementPlan, on_delete=models.PROTECT)
    operator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_id = models.UUIDField(unique=True)
    sequence = models.PositiveIntegerField()
    key_id = models.CharField(max_length=80)
    payload = models.BinaryField()
    signature = models.BinaryField()
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def document(self):
        import json

        return json.loads(bytes(self.payload))

    class Meta:
        permissions = [
            ("sign_license", "Can sign licenses"),
            ("export_license", "Can export signed license documents"),
        ]
        constraints = [models.UniqueConstraint(fields=["installation", "sequence"], name="unique_license_sequence")]


class ApiCredential(models.Model):
    """Machine credential for a vendor operator. Only the SHA-256 digest is stored."""

    operator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    name = models.CharField(max_length=120)
    digest = models.CharField(max_length=64, unique=True)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.name} ({self.operator})"


class ActivationRecord(models.Model):
    """Every activation or renewal request the vendor processed, with its outcome."""

    operator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_digest = models.CharField(max_length=64)
    request_id = models.UUIDField()
    operation = models.CharField(max_length=16)
    installation = models.ForeignKey(Installation, null=True, on_delete=models.PROTECT)
    last_sequence = models.PositiveIntegerField(null=True)
    issuance = models.ForeignKey(Issuance, null=True, on_delete=models.PROTECT)
    outcome = models.CharField(max_length=32)
    created_at = models.DateTimeField(auto_now_add=True)


class AuditEvent(models.Model):
    """Append-only vendor audit trail; the admin exposes it read-only."""

    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)
    action = models.CharField(max_length=64)
    target = models.CharField(max_length=200, blank=True)
    detail = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)


class SigningKey(models.Model):
    """Public metadata for a vendor signing key. The private key never enters the database.

    Registration makes key identifiers eligible for a signed trust publication.
    """

    key_id = models.CharField(max_length=80, unique=True)
    public_key = models.CharField(max_length=64)  # base64 raw Ed25519 public key
    fingerprint = models.CharField(max_length=64)  # SHA-256 of the raw public key
    notes = models.TextField(blank=True)
    registered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.key_id


class LicenseTrustSnapshot(models.Model):
    installation = models.ForeignKey(Installation, on_delete=models.PROTECT)
    sequence = models.PositiveBigIntegerField()
    payload = models.BinaryField()
    signature = models.BinaryField()
    operator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-sequence"]
        permissions = [("publish_license_trust", "Can publish signed license trust snapshots")]
        constraints = [
            models.UniqueConstraint(fields=["installation", "sequence"], name="uq_vendor_trust_sequence"),
        ]


class InstallationCredential(models.Model):
    """Machine credential an installation uses to submit online activation requests."""

    installation = models.ForeignKey(Installation, on_delete=models.PROTECT, related_name="credentials")
    digest = models.CharField(max_length=64, unique=True)
    active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)


class OnlineActivationRequest(models.Model):
    """An installation-submitted activation or renewal request awaiting vendor review.

    The installation never chooses its plan or term: a vendor operator approves the
    request in the console, which issues through the same idempotent service.
    """

    PENDING, ISSUED, REJECTED = "PENDING", "ISSUED", "REJECTED"
    STATUSES = [(PENDING, PENDING), (ISSUED, ISSUED), (REJECTED, REJECTED)]

    installation = models.ForeignKey(Installation, on_delete=models.PROTECT, related_name="online_requests")
    request_id = models.UUIDField(unique=True)
    raw = models.TextField()
    request_digest = models.CharField(max_length=64)
    operation = models.CharField(max_length=16)
    last_sequence = models.PositiveIntegerField(null=True)
    status = models.CharField(max_length=16, choices=STATUSES, default=PENDING)
    issuance = models.ForeignKey(Issuance, null=True, blank=True, on_delete=models.PROTECT)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT
    )
    reason = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        permissions = [("review_onlineactivationrequest", "Can approve or reject online activation requests")]
