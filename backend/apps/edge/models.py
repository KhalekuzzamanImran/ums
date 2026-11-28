from apps.common.models import ActiveModel, BaseModel
from django.db import models


class EdgeCollector(ActiveModel):
    site = models.ForeignKey("organizations.Site", on_delete=models.PROTECT)
    name = models.CharField(max_length=120)
    token_digest = models.CharField(max_length=64, editable=False)
    last_heartbeat_at = models.DateTimeField(null=True, blank=True)


class EdgeAssignment(ActiveModel):
    collector = models.ForeignKey(
        EdgeCollector, on_delete=models.PROTECT, related_name="assignments"
    )
    controller = models.ForeignKey("devices.BacnetController", on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["controller"],
                condition=models.Q(is_active=True),
                name="uq_active_bacnet_edge_owner",
            )
        ]


class EdgeRevision(BaseModel):
    collector = models.ForeignKey(EdgeCollector, on_delete=models.PROTECT, related_name="revisions")
    number = models.PositiveIntegerField()
    payload = models.JSONField()
    acknowledged_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["collector", "number"], name="uq_edge_revision_number"),
        ]


class EdgeReceipt(BaseModel):
    collector = models.ForeignKey(EdgeCollector, on_delete=models.PROTECT)
    batch_id = models.UUIDField()
    payload_digest = models.CharField(max_length=64)
    acknowledgment = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["collector", "batch_id"], name="uq_edge_batch"),
        ]
