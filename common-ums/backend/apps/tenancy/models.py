from apps.common.models import BaseModel
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import Q

tenant_code_validator = RegexValidator(
    regex=r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$",
    message="Use 1–63 lowercase letters, numbers, or internal hyphens.",
)


class TenantStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    SUSPENDED = "SUSPENDED", "Suspended"
    DEACTIVATED = "DEACTIVATED", "Deactivated"


class Tenant(BaseModel):
    """Application data and administration boundary, independent of licensing."""

    code = models.CharField(max_length=63, unique=True, validators=[tenant_code_validator])
    name = models.CharField(max_length=200)
    status = models.CharField(
        max_length=20,
        choices=TenantStatus.choices,
        default=TenantStatus.ACTIVE,
        db_index=True,
    )

    class Meta:
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=TenantStatus.values), name="ck_tenant_valid_status"
            )
        ]

    def clean(self):
        self.code = self.code.strip().lower()
        super().clean()

    def save(self, *args, **kwargs):
        self.code = self.code.strip().lower()
        self.full_clean()
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"code"}
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class MembershipStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    INACTIVE = "INACTIVE", "Inactive"


class TenantMembershipQuerySet(models.QuerySet):
    def current(self, at):
        return self.filter(
            Q(valid_from__isnull=True) | Q(valid_from__lte=at),
            Q(valid_to__isnull=True) | Q(valid_to__gt=at),
            status=MembershipStatus.ACTIVE,
            tenant__status=TenantStatus.ACTIVE,
            user__is_active=True,
        )


class TenantMembership(BaseModel):
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="memberships")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="tenant_memberships"
    )
    status = models.CharField(
        max_length=10, choices=MembershipStatus.choices, default=MembershipStatus.INACTIVE
    )
    valid_from = models.DateTimeField(null=True, blank=True)
    valid_to = models.DateTimeField(null=True, blank=True)
    objects = TenantMembershipQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "user"], name="uq_tenant_member_user"),
            models.CheckConstraint(
                condition=Q(status__in=MembershipStatus.values), name="ck_tenant_member_status"
            ),
            models.CheckConstraint(
                condition=Q(valid_to__isnull=True)
                | Q(valid_from__isnull=True)
                | Q(valid_to__gt=models.F("valid_from")),
                name="ck_tenant_member_validity",
            ),
        ]
        indexes = [models.Index(fields=["user", "status"], name="ix_tenant_member_user_status")]

    def clean(self):
        super().clean()
        if (
            self.status == MembershipStatus.ACTIVE
            and self.tenant_id
            and self.tenant.status != TenantStatus.ACTIVE
        ):
            raise ValidationError({"status": "Membership activation requires an active tenant."})
