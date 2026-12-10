"""Tenant user provisioning by invitation (owner-approved policy, 2026-12-07).

* Creating an invitation requires organization-wide ``organizations.add_userinvitation``
  and ``organizations.add_organizationmembership``; the requested role and scope pass the
  same no-escalation checks as direct membership grants, and are checked again, against
  the inviter's *current* authority, when the invitation is accepted.
* A new account is created inactive with no usable password and stays pending until the
  invitee activates it and sets their own password. Existing accounts confirm with their
  current password. Deactivated accounts are never reactivated by an invitation.
* The invitation secret is 256 bits from ``secrets``; only its SHA-256 digest is stored.
  It is single-use, expires after ``TENANT_INVITATION_TTL_HOURS`` (24 by default), and a
  resend supersedes every earlier pending invitation for the same person.
* Passwords are never sent. Delivery goes through ``invitation_delivery``; with no
  approved provider configured, invitations cannot be created.
* Every creation, resend, revocation and activation is audited.
"""

import hashlib
import re
import secrets
from datetime import timedelta

from apps.audit.services.writer import AuditWriter
from apps.organizations.models import (
    InvitationStatus,
    OrganizationMembership,
    Role,
    UserInvitation,
)
from apps.organizations.services import administration as admin
from apps.organizations.services.invitation_delivery import deliver
from apps.tenancy.models import MembershipStatus, TenantMembership, TenantStatus
from apps.users.models import User
from django.conf import settings
from django.contrib.auth.password_validation import (
    CommonPasswordValidator,
    MinimumLengthValidator,
    get_default_password_validators,
    validate_password,
)
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone


class InvalidInvitation(Exception):
    """Unknown, expired, revoked, superseded or already used: deliberately indistinguishable."""


def _digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _status(invitation, now):
    if invitation.status == InvitationStatus.PENDING and invitation.expires_at <= now:
        return "EXPIRED"
    return invitation.status


def _scope(invitation):
    if invitation.location_id:
        return {
            "level": "location",
            "id": invitation.location.public_id,
            "name": invitation.location.name,
        }
    if invitation.site_id:
        return {"level": "site", "id": invitation.site.public_id, "name": invitation.site.name}
    if invitation.organization_unit_id:
        unit = invitation.organization_unit
        return {"level": "unit", "id": unit.public_id, "name": unit.name}
    return {"level": "organization", "id": None, "name": None}


def _document(invitation, now):
    return {
        "id": invitation.public_id,
        "email": invitation.email,
        "role": {
            "id": invitation.role.public_id,
            "code": invitation.role.code,
            "name": invitation.role.name,
        },
        "scope": _scope(invitation),
        "status": _status(invitation, now),
        "account": "new" if invitation.created_account else "existing",
        "expires_at": invitation.expires_at,
        "invited_by": invitation.invited_by.email,
        "created_at": invitation.created_at,
        "accepted_at": invitation.accepted_at,
        "delivery": invitation.delivery,
    }


def _audit(actor, organization, action, invitation, changes=None):
    AuditWriter.write(
        category="ADMINISTRATION",
        action=action,
        actor_user=actor,
        organization=organization,
        object_type="UserInvitation",
        object_id=str(invitation.public_id),
        object_repr=invitation.email[:500],
        changes=changes or {},
    )


def _require_inviter(user, organization):
    admin.require(user, organization, "organizations.add_userinvitation")
    admin.require(user, organization, "organizations.add_organizationmembership")


def _active_scope(organization, scope):
    fields = admin._scope_fields(organization, scope)
    location = fields.get("location")
    if location is not None and not location.site.is_active:
        raise ValidationError("The location must belong to an active site.")
    return fields


def _invitee(organization, email):
    """The pending or existing account for ``email``; refuses unusable targets."""
    address = User.objects.normalize_identity_email(email)
    accounts = User.objects.select_for_update()
    account = accounts.filter(email__iexact=address).first()
    if account is None:
        account = User(email=address, is_active=False)
        account.set_unusable_password()
        try:
            with transaction.atomic():
                account.save()
        except IntegrityError:
            account = accounts.filter(email__iexact=address).first()
            if account is None:
                raise
        else:
            return account, True
    if account.is_active:
        memberships = TenantMembership.objects.filter(
            user=account, tenant_id=organization.tenant_id
        )
        if memberships.exists() and not memberships.current(timezone.now()).exists():
            # A suspended or inactive tenant membership is a platform decision.
            raise ValidationError("This person cannot be invited to this tenant.")
        return account, False
    if _pending_account(account):
        return account, True
    # Deactivated accounts are never revived by an invitation.
    raise ValidationError("This person cannot be invited to this tenant.")


def _pending_account(account):
    return (
        not account.is_active
        and account.last_login is None
        and not account.has_usable_password()
        and UserInvitation.objects.filter(user=account, created_account=True).exists()
    )


def _issue(user, organization, *, account, created, role, scope):
    token = secrets.token_urlsafe(32)
    invitation = UserInvitation.objects.create(
        tenant_id=organization.tenant_id,
        organization=organization,
        email=account.email,
        user=account,
        created_account=created,
        role=role,
        token_digest=_digest(token),
        expires_at=timezone.now() + timedelta(hours=settings.TENANT_INVITATION_TTL_HOURS),
        invited_by=user,
        delivery=settings.TENANT_INVITATION_DELIVERY,
        **scope,
    )
    receipt = deliver(invitation, token)
    return invitation, receipt


def list_invitations(user, organization, *, status=None, page=1, size=50):
    admin.require(user, organization, "organizations.view_userinvitation")
    rows = (
        UserInvitation.objects.filter(organization=organization)
        .select_related("role", "invited_by", "site", "organization_unit", "location")
        .order_by("-created_at", "pk")
    )
    now = timezone.now()
    if status == "EXPIRED":
        rows = rows.filter(status=InvitationStatus.PENDING, expires_at__lte=now)
    elif status == InvitationStatus.PENDING:
        rows = rows.filter(status=status, expires_at__gt=now)
    elif status:
        rows = rows.filter(status=status)
    start = (page - 1) * size
    batch = list(rows[start : start + size + 1])
    return {
        "results": [_document(row, now) for row in batch[:size]],
        "page": page,
        "has_next": len(batch) > size,
    }


def get_invitation(user, organization, invitation_id):
    admin.require(user, organization, "organizations.view_userinvitation")
    invitation = UserInvitation.objects.get(organization=organization, public_id=invitation_id)
    return _document(invitation, timezone.now())


def assignable_roles(user, organization):
    _require_inviter(user, organization)
    roles = Role.objects.filter(organization=organization, is_active=True).order_by("name", "pk")
    held = admin.held_permissions(user, organization)
    return [
        {"id": role.public_id, "code": role.code, "name": role.name}
        for role in roles.prefetch_related("permissions__content_type")
        if user.is_superuser or {admin._label(p) for p in role.permissions.all()} <= held
    ]


@transaction.atomic
def create_invitation(user, organization, values):
    _require_inviter(user, organization)
    email = values.get("email")
    if not isinstance(email, str) or "@" not in email.strip():
        raise ValidationError("An email address is required.")
    if User.objects.normalize_identity_email(email) == User.objects.normalize_identity_email(
        user.email
    ):
        raise PermissionDenied("You cannot change your own access.")
    role = Role.objects.filter(public_id=values.get("role"), organization=organization).first()
    if role is None:
        raise ValidationError("Unknown role.")
    admin._assert_role_assignable(user, organization, role)
    scope = _active_scope(organization, values.get("scope"))
    account, created = _invitee(organization, email)
    if UserInvitation.objects.filter(
        organization=organization, user=account, status=InvitationStatus.PENDING
    ).exists():
        raise ValidationError("A pending invitation exists; resend or revoke it.")
    try:
        with transaction.atomic():
            invitation, receipt = _issue(
                user,
                organization,
                account=account,
                created=created,
                role=role,
                scope=scope,
            )
    except IntegrityError as exc:
        raise ValidationError("A pending invitation exists; resend or revoke it.") from exc
    _audit(
        user,
        organization,
        "INVITATION_CREATE",
        invitation,
        {
            "role": role.code,
            "scope": _scope(invitation)["level"],
            "account": "new" if created else "existing",
        },
    )
    return {**_document(invitation, timezone.now()), **receipt}


def _locked(organization, invitation_id):
    invitation = (
        UserInvitation.objects.select_for_update(of=("self",))
        .select_related("role", "invited_by", "site", "organization_unit", "location", "user")
        .filter(public_id=invitation_id, organization=organization)
        .first()
    )
    if invitation is None:
        raise UserInvitation.DoesNotExist
    return invitation


@transaction.atomic
def resend_invitation(user, organization, invitation_id):
    _require_inviter(user, organization)
    admin.require(user, organization, "organizations.change_userinvitation")
    previous = _locked(organization, invitation_id)
    if previous.status != InvitationStatus.PENDING:
        raise ValidationError("Only pending or expired invitations can be resent.")
    if previous.user_id == user.pk:
        raise PermissionDenied("You cannot change your own access.")
    admin._assert_role_assignable(user, organization, previous.role)
    account, created = _invitee(organization, previous.email)
    if account.pk != previous.user_id:
        raise ValidationError("The invitation address has changed.")
    scope = _active_scope(organization, _scope(previous))
    previous.status = InvitationStatus.SUPERSEDED
    previous.revoked_at = timezone.now()
    previous.save(update_fields=["status", "revoked_at", "updated_at"])
    invitation, receipt = _issue(
        user,
        organization,
        account=account,
        created=created,
        role=previous.role,
        scope=scope,
    )
    _audit(
        user, organization, "INVITATION_RESEND", invitation, {"supersedes": str(previous.public_id)}
    )
    return {**_document(invitation, timezone.now()), **receipt}


@transaction.atomic
def revoke_invitation(user, organization, invitation_id):
    admin.require(user, organization, "organizations.change_userinvitation")
    invitation = _locked(organization, invitation_id)
    if invitation.status != InvitationStatus.PENDING:
        raise ValidationError("Only pending invitations can be revoked.")
    invitation.status = InvitationStatus.REVOKED
    invitation.revoked_at = timezone.now()
    invitation.save(update_fields=["status", "revoked_at", "updated_at"])
    _audit(user, organization, "INVITATION_REVOKE", invitation)
    return _document(invitation, timezone.now())


def _usable(token, *, lock):
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise InvalidInvitation
    rows = UserInvitation.objects.select_related(
        "organization",
        "organization__tenant",
        "role",
        "invited_by",
        "user",
        "site",
        "organization_unit",
        "location",
    )
    if lock:
        rows = rows.select_for_update(of=("self",))
    invitation = rows.filter(token_digest=_digest(token)).first()
    if (
        invitation is None
        or _status(invitation, timezone.now()) != InvitationStatus.PENDING
        or not invitation.organization.is_active
        or invitation.organization.tenant_id != invitation.tenant_id
        or invitation.organization.tenant.status != TenantStatus.ACTIVE
    ):
        raise InvalidInvitation
    return invitation


def inspect_invitation(token):
    """What the activation page may show before the invitee commits."""
    invitation = _usable(token, lock=False)
    return {
        "email": invitation.email,
        "organization": invitation.organization.name,
        "account": "new"
        if invitation.created_account and not invitation.user.is_active
        else "existing",
        "expires_at": invitation.expires_at,
    }


@transaction.atomic
def accept_invitation(token, *, password, first_name="", last_name=""):
    invitation = _usable(token, lock=True)
    organization, account = invitation.organization, invitation.user
    account = User.objects.select_for_update().get(pk=account.pk)
    if invitation.email != account.email:
        raise InvalidInvitation
    try:
        _require_inviter(invitation.invited_by, organization)
        admin._assert_role_assignable(invitation.invited_by, organization, invitation.role)
        scope = _active_scope(organization, _scope(invitation))
    except (PermissionDenied, ValidationError) as exc:
        raise InvalidInvitation from exc
    establishing_password = invitation.created_account and not account.is_active
    if establishing_password:
        if not _pending_account(account):
            raise InvalidInvitation
        account.first_name, account.last_name = first_name[:150], last_name[:150]
        validate_password(
            password,
            account,
            password_validators=[
                MinimumLengthValidator(min_length=12),
                CommonPasswordValidator(),
                *get_default_password_validators(),
            ],
        )
        account.set_password(password)
        account.is_active = True
        account.save()
    elif not (account.is_active and account.check_password(password)):
        raise PermissionDenied("The password does not match this account.")
    memberships = TenantMembership.objects.filter(tenant_id=invitation.tenant_id, user=account)
    if not memberships.exists():
        TenantMembership.objects.create(
            tenant_id=invitation.tenant_id, user=account, status=MembershipStatus.ACTIVE
        )
    elif not memberships.current(timezone.now()).exists():
        raise InvalidInvitation
    scope = dict.fromkeys(("organization_unit", "site", "location")) | scope
    membership = OrganizationMembership.objects.filter(
        user=account, organization=organization, role=invitation.role, is_active=True, **scope
    ).first()
    if membership is None:
        membership = OrganizationMembership.objects.create(
            user=account, organization=organization, role=invitation.role, **scope
        )
    elif not membership.is_current():
        raise InvalidInvitation
    invitation.status = InvitationStatus.ACCEPTED
    invitation.accepted_at = timezone.now()
    invitation.save(update_fields=["status", "accepted_at", "updated_at"])
    _audit(
        account,
        organization,
        "INVITATION_ACCEPT",
        invitation,
        {
            "membership": str(membership.public_id),
            "account": "new" if establishing_password else "existing",
        },
    )
    return {"email": account.email, "organization": organization.name}
