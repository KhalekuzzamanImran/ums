from django.conf import settings
from django.db import models


class Customer(models.Model):
    name = models.CharField(max_length=200)
    active = models.BooleanField(default=True)
    contact_email = models.EmailField(blank=True)

    def __str__(self):
        return self.name


class Installation(models.Model):
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT)
    installation_id = models.UUIDField()
    tenant_id = models.UUIDField()
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["installation_id", "tenant_id"], name="unique_binding")]


class EntitlementPlan(models.Model):
    name = models.CharField(max_length=200)
    modules = models.JSONField(default=list)
    features = models.JSONField(default=list)
    device_capacity = models.PositiveIntegerField()
    collector_capacity = models.PositiveIntegerField()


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

    class Meta:
        permissions = [("sign_license", "Can sign licenses")]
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
