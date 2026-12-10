from apps.common.models import BaseModel
from django.db import models


class Installation(BaseModel):
    singleton = models.PositiveSmallIntegerField(default=1, unique=True, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(singleton=1), name="ck_installation_singleton"
            )
        ]


class InstalledLicense(BaseModel):
    tenant = models.OneToOneField("tenancy.Tenant", on_delete=models.PROTECT)
    installation = models.ForeignKey(Installation, on_delete=models.PROTECT)
    vendor_license_id = models.UUIDField()
    sequence = models.PositiveBigIntegerField()
    payload = models.BinaryField()
    signature = models.BinaryField()


class LicenseTrustSnapshot(BaseModel):
    tenant = models.ForeignKey("tenancy.Tenant", on_delete=models.PROTECT)
    installation = models.ForeignKey(Installation, on_delete=models.PROTECT)
    sequence = models.PositiveBigIntegerField()
    payload = models.BinaryField()
    signature = models.BinaryField()

    class Meta:
        ordering = ["-sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "installation", "sequence"], name="uq_license_trust_sequence"
            ),
        ]
