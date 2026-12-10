from __future__ import annotations

from apps.common.models import ActiveModel, BaseModel
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone


class Organization(ActiveModel):
    # Nullable during staged migration until existing organizations have an
    # explicit, reviewed tenant mapping. This is not a tenancy boundary by itself.
    tenant = models.ForeignKey(
        "tenancy.Tenant",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="organizations",
    )
    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    timezone = models.CharField(max_length=64, default="UTC")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class OrganizationUnitType(models.TextChoices):
    GROUP = "GROUP", "Group"
    CONCERN = "CONCERN", "Concern"


class OrganizationUnit(ActiveModel):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="units")
    parent_unit = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )
    type = models.CharField(max_length=20, choices=OrganizationUnitType.choices, db_index=True)
    code = models.CharField(max_length=50)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "code"], name="uq_org_unit_code")
        ]
        indexes = [models.Index(fields=["organization", "type", "is_active"])]

    def clean(self):
        if self.parent_unit_id:
            if self.parent_unit_id == self.id:
                raise ValidationError({"parent_unit": "A unit cannot be its own parent."})
            if self.parent_unit.organization_id != self.organization_id:
                raise ValidationError(
                    {"parent_unit": "Parent unit must belong to the same organization."}
                )
            node = self.parent_unit
            visited = {self.id}
            while node:
                if node.id in visited:
                    raise ValidationError(
                        {"parent_unit": "Organization unit hierarchy cannot contain cycles."}
                    )
                visited.add(node.id)
                node = node.parent_unit
        if (
            self.type == OrganizationUnitType.CONCERN
            and self.parent_unit_id
            and self.parent_unit.type != OrganizationUnitType.GROUP
        ):
            raise ValidationError({"parent_unit": "A concern may only be placed under a group."})

    def save(self, *args, **kwargs):
        self.code = self.code.strip().upper()
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Site(ActiveModel):
    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="sites")
    concern = models.ForeignKey(OrganizationUnit, on_delete=models.PROTECT, related_name="sites")
    code = models.CharField(max_length=50)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    timezone = models.CharField(max_length=64, default="UTC")
    address = models.TextField(blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "code"], name="uq_site_org_code")
        ]
        indexes = [models.Index(fields=["organization", "is_active"])]

    def clean(self):
        if self.concern.organization_id != self.organization_id:
            raise ValidationError({"concern": "Concern must belong to the same organization."})
        if self.concern.type != OrganizationUnitType.CONCERN:
            raise ValidationError(
                {"concern": "Site must reference an organization unit of type CONCERN."}
            )

    def save(self, *args, **kwargs):
        self.code = self.code.strip().upper()
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Location(ActiveModel):
    site = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="locations")
    parent_location = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )
    code = models.CharField(max_length=50)
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    location_type = models.CharField(max_length=50, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["site", "code"], name="uq_location_site_code")
        ]
        indexes = [models.Index(fields=["site", "is_active"])]

    def clean(self):
        if self.parent_location_id:
            if self.parent_location_id == self.id:
                raise ValidationError({"parent_location": "A location cannot be its own parent."})
            if self.parent_location.site_id != self.site_id:
                raise ValidationError(
                    {"parent_location": "Parent location must belong to the same site."}
                )
            node = self.parent_location
            visited = {self.id}
            while node:
                if node.id in visited:
                    raise ValidationError(
                        {"parent_location": "Location hierarchy cannot contain cycles."}
                    )
                visited.add(node.id)
                node = node.parent_location

    def save(self, *args, **kwargs):
        self.code = self.code.strip().upper()
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Role(ActiveModel):
    organization = models.ForeignKey(
        Organization, null=True, blank=True, on_delete=models.CASCADE, related_name="roles"
    )
    code = models.CharField(max_length=80)
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    permissions = models.ManyToManyField(Permission, blank=True, related_name="debonair_roles")
    is_system = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "code"], name="uq_role_org_code")
        ]

    def save(self, *args, **kwargs):
        self.code = self.code.strip().upper()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class OrganizationMembership(ActiveModel):
    user = models.ForeignKey(
        "users.User", on_delete=models.CASCADE, related_name="organization_memberships"
    )
    organization = models.ForeignKey(
        Organization, null=True, blank=True, on_delete=models.CASCADE, related_name="memberships"
    )
    site = models.ForeignKey(
        Site, null=True, blank=True, on_delete=models.CASCADE, related_name="memberships"
    )
    tenant = models.ForeignKey("tenancy.Tenant", null=True, blank=True, on_delete=models.PROTECT)
    organization_unit = models.ForeignKey(
        OrganizationUnit, null=True, blank=True, on_delete=models.PROTECT
    )
    location = models.ForeignKey(Location, null=True, blank=True, on_delete=models.PROTECT)
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="memberships")
    valid_from = models.DateTimeField(null=True, blank=True)
    valid_to = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "organization", "site", "role"], name="uq_membership_scope_role"
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        tenant__isnull=False,
                        organization__isnull=True,
                        site__isnull=True,
                        organization_unit__isnull=True,
                        location__isnull=True,
                    )
                    | (
                        Q(tenant__isnull=True, organization__isnull=False)
                        & (
                            Q(organization_unit__isnull=True, location__isnull=True)
                            | Q(
                                site__isnull=True,
                                organization_unit__isnull=False,
                                location__isnull=True,
                            )
                            | Q(
                                site__isnull=True,
                                organization_unit__isnull=True,
                                location__isnull=False,
                            )
                        )
                    )
                ),
                name="ck_membership_scope_shape",
            ),
            models.UniqueConstraint(
                fields=["user", "tenant", "role"],
                condition=Q(tenant__isnull=False),
                name="uq_tenant_role_assignment",
            ),
            models.UniqueConstraint(
                fields=["user", "organization_unit", "role"],
                condition=Q(organization_unit__isnull=False),
                name="uq_unit_role_assignment",
            ),
            models.UniqueConstraint(
                fields=["user", "location", "role"],
                condition=Q(location__isnull=False),
                name="uq_location_role_assignment",
            ),
            models.CheckConstraint(
                condition=Q(valid_to__isnull=True)
                | Q(valid_from__isnull=True)
                | Q(valid_to__gt=models.F("valid_from")),
                name="ck_membership_validity",
            ),
        ]
        indexes = [models.Index(fields=["user", "organization", "site", "is_active"])]

    def clean(self):
        if (
            self.organization_unit_id
            and self.organization_unit.organization_id != self.organization_id
        ):
            raise ValidationError({"organization_unit": "Unit must belong to the organization."})
        if self.location_id and self.location.site.organization_id != self.organization_id:
            raise ValidationError({"location": "Location must belong to the organization."})
        if self.tenant_id and not (self.role.organization_id is None and self.role.is_system):
            raise ValidationError({"role": "Tenant grants require a platform role template."})
        if self.site_id and self.site.organization_id != self.organization_id:
            raise ValidationError(
                {"site": "Membership site must belong to the selected organization."}
            )
        if self.role.organization_id not in (None, self.organization_id):
            raise ValidationError({"role": "Role is not valid for this organization."})

    def is_current(self, at=None):
        at = at or timezone.now()
        return (
            self.is_active
            and (self.valid_from is None or self.valid_from <= at)
            and (self.valid_to is None or self.valid_to > at)
        )

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class InvitationStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    ACCEPTED = "ACCEPTED", "Accepted"
    REVOKED = "REVOKED", "Revoked"
    SUPERSEDED = "SUPERSEDED", "Superseded by a resend"


class UserInvitation(BaseModel):
    """A single-use, expiring invitation to join an organization with one role grant.

    Only the SHA-256 digest of the 256-bit invitation secret is stored. The grant is
    created when the invitee activates; a new account stays inactive (pending, without a
    usable password) until then, and the invitee sets their own password.
    """

    tenant = models.ForeignKey("tenancy.Tenant", on_delete=models.PROTECT, related_name="+")
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="invitations"
    )
    email = models.EmailField()
    user = models.ForeignKey("users.User", on_delete=models.PROTECT, related_name="invitations")
    created_account = models.BooleanField(default=False)
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="invitations")
    organization_unit = models.ForeignKey(
        OrganizationUnit, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    site = models.ForeignKey(
        Site, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    location = models.ForeignKey(
        Location, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    token_digest = models.CharField(max_length=64, unique=True)
    status = models.CharField(
        max_length=12, choices=InvitationStatus.choices, default=InvitationStatus.PENDING
    )
    expires_at = models.DateTimeField()
    invited_by = models.ForeignKey("users.User", on_delete=models.PROTECT, related_name="+")
    delivery = models.CharField(max_length=20)
    accepted_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "user"],
                condition=Q(status="PENDING"),
                name="uq_invitation_pending_per_user",
            ),
            models.CheckConstraint(
                condition=Q(status__in=["PENDING", "ACCEPTED", "REVOKED", "SUPERSEDED"]),
                name="ck_invitation_status",
            ),
            models.CheckConstraint(
                condition=Q(
                    organization_unit__isnull=True, site__isnull=True, location__isnull=True
                )
                | Q(organization_unit__isnull=False, site__isnull=True, location__isnull=True)
                | Q(organization_unit__isnull=True, site__isnull=False, location__isnull=True)
                | Q(organization_unit__isnull=True, site__isnull=True, location__isnull=False),
                name="ck_invitation_scope_shape",
            ),
        ]
        indexes = [models.Index(fields=["organization", "status"], name="ix_invitation_org_status")]
