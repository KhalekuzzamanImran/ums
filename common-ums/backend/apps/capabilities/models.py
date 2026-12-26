from apps.common.models import ActiveModel, BaseModel
from django.core.validators import RegexValidator
from django.db import models

code_validator = RegexValidator(r"\A[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*\Z")


class CapabilityCatalog(models.Model):
    """A single lock row serializes catalog publication and tenant configuration."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(pk=1), name="ck_capability_catalog_singleton")
        ]


class ProductModule(ActiveModel):
    code = models.CharField(max_length=100, unique=True, validators=[code_validator])
    label = models.CharField(max_length=150)
    dependencies = models.JSONField(default=list, blank=True)

    def __str__(self):
        return self.code


class ProductFeature(ActiveModel):
    module = models.ForeignKey(ProductModule, on_delete=models.PROTECT)
    code = models.CharField(max_length=100, unique=True, validators=[code_validator])
    label = models.CharField(max_length=150)
    dependencies = models.JSONField(default=list, blank=True)
    permissions = models.JSONField(default=list, blank=True)

    def __str__(self):
        return self.code


class TenantCapabilityConfiguration(BaseModel):
    tenant = models.OneToOneField("tenancy.Tenant", on_delete=models.PROTECT)
    modules = models.JSONField(default=list, blank=True)
    features = models.JSONField(default=list, blank=True)
