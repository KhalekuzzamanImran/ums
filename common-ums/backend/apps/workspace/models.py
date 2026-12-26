from apps.common.models import BaseModel
from django.db import models


class WorkspaceRevision(BaseModel):
    organization = models.ForeignKey("organizations.Organization", on_delete=models.PROTECT)
    version = models.PositiveIntegerField()
    definition = models.JSONField()
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "version"], name="uq_workspace_organization_version"
            ),
            models.CheckConstraint(condition=models.Q(version__gt=0), name="ck_workspace_version"),
        ]
