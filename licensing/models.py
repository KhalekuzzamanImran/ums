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
