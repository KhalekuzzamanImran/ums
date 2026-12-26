"""Organization administration for tenant administrators (UI-14).

Every action requires an organization-wide grant of the matching model permission, and
nothing here can raise the caller's own reach:

* a role may carry only permissions the caller already holds organization-wide, from the
  tenant-domain apps in ``ASSIGNABLE_APPS`` (platform, licensing, identity and credential
  permissions are never assignable here);
* a membership may only use such a role, and callers cannot change their own memberships;
* revocation ends a membership's validity; nothing is deleted, so access fails closed and
  the history remains auditable.

User accounts are not created here: an assignee must already be a current member of the
organization's tenant. Every change is written to the audit log.
"""

import re
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from apps.audit.services.writer import AuditWriter
from apps.organizations.models import (
    Location,
    Organization,
    OrganizationMembership,
    OrganizationUnit,
    Role,
    Site,
)
from apps.organizations.services.access import PermissionService, ResourceScope
from apps.tenancy.models import TenantMembership
from apps.users.models import User
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

ASSIGNABLE_APPS = frozenset(
    {
        "organizations",
        "devices",
        "telemetry",
        "metrics",
        "configuration",
        "alerts",
        "maintenance",
        "notifications",
        "reports",
        "business",
        "workspace",
        "audit",
        "catalog",
    }
)
ROLE_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
PERMISSION_LIMIT = 300


def _current_member(user, organization):
    return (
        user.is_authenticated
        and user.is_active
        and TenantMembership.objects.current(timezone.now())
        .filter(user=user, tenant_id=organization.tenant_id)
        .exists()
    )


def require(user, organization, permission):
    """Raise unless the caller holds ``permission`` organization-wide right now."""
    if not _current_member(user, organization):
        raise PermissionDenied
    scope = ResourceScope.from_grants(
        PermissionService.grants(user, organization, permission), organization
    )
    if not scope.organization_wide:
        raise PermissionDenied


def _label(permission):
    return f"{permission.content_type.app_label}.{permission.codename}"


def held_permissions(user, organization):
    """Permissions the caller holds organization-wide in this organization."""
    memberships = PermissionService.memberships(user, organization).filter(
        organization_unit__isnull=True, site__isnull=True, location__isnull=True
    )
    rows = Permission.objects.filter(debonair_roles__memberships__in=memberships).select_related(
        "content_type"
    )
    return {_label(permission) for permission in rows}


def assignable_permissions(user, organization):
    held = held_permissions(user, organization)
    rows = (
        Permission.objects.filter(content_type__app_label__in=ASSIGNABLE_APPS)
        .select_related("content_type")
        .order_by("content_type__app_label", "codename")
    )
    return [
        {"code": _label(row), "name": row.name}
        for row in rows
        if user.is_superuser or _label(row) in held
    ]


def _resolve_permissions(user, organization, codes):
    if not isinstance(codes, list) or len(codes) > PERMISSION_LIMIT:
        raise ValidationError("Permissions must be a list of at most 300 codes.")
    allowed = {row["code"] for row in assignable_permissions(user, organization)}
    unknown = sorted(set(codes) - allowed)
    if unknown:
        # Unassignable and unknown codes are reported alike: nothing reveals what exists.
        raise PermissionDenied(f"Not assignable by you: {', '.join(unknown[:5])}")
    rows = []
    for code in sorted(set(codes)):
        app_label, codename = code.split(".", 1)
        rows.append(Permission.objects.get(content_type__app_label=app_label, codename=codename))
    return rows


def _role_document(role):
    return {
        "id": role.public_id,
        "code": role.code,
        "name": role.name,
        "description": role.description,
        "system": role.is_system or role.organization_id is None,
        "active": role.is_active,
        "permissions": sorted(_label(p) for p in role.permissions.select_related("content_type")),
        "members": role.memberships.filter(is_active=True).count(),
    }


def list_roles(user, organization):
    require(user, organization, "organizations.view_role")
    roles = Role.objects.filter(organization=organization).order_by("code")
    return [_role_document(role) for role in roles]


def _assert_within_reach(user, organization, role):
    """The role's permissions must all be ones the caller holds organization-wide."""
    if user.is_superuser:
        return
    held = held_permissions(user, organization)
    labels = {_label(p) for p in role.permissions.select_related("content_type")}
    if not labels <= held:
        raise PermissionDenied("The role carries permissions you do not hold.")


def _assert_role_assignable(user, organization, role):
    if role.organization_id not in (None, organization.pk) or not role.is_active:
        raise ValidationError("The role is not available in this organization.")
    _assert_within_reach(user, organization, role)


@transaction.atomic
def create_role(user, organization, values):
    require(user, organization, "organizations.add_role")
    code = values.get("code", "")
    if not isinstance(code, str) or not ROLE_CODE.match(code):
        raise ValidationError("Role code must be 1-80 letters, digits, '_' or '-'.")
    if Role.objects.filter(organization=organization, code=code.strip().upper()).exists():
        raise ValidationError("A role with this code exists.")
    permissions = _resolve_permissions(user, organization, values.get("permissions", []))
    role = Role.objects.create(
        organization=organization,
        code=code,
        name=_text(values.get("name"), 150, "name"),
        description=_text(values.get("description", ""), 1000, "description", blank=True),
    )
    role.permissions.set(permissions)
    _audit(
        user, organization, "ROLE_CREATE", role, {"permissions": [_label(p) for p in permissions]}
    )
    return _role_document(role)


@transaction.atomic
def update_role(user, organization, role_id, values):
    require(user, organization, "organizations.change_role")
    role = (
        Role.objects.select_for_update()
        .filter(public_id=role_id, organization=organization)
        .first()
    )
    if role is None:
        raise Role.DoesNotExist
    if role.is_system:
        raise PermissionDenied("System roles are managed by the platform.")
    # Editing a role changes what its members hold: the caller must hold all of it.
    _assert_within_reach(user, organization, role)
    changes = {}
    if "name" in values:
        role.name = _text(values["name"], 150, "name")
        changes["name"] = role.name
    if "description" in values:
        role.description = _text(values["description"], 1000, "description", blank=True)
    if "permissions" in values:
        permissions = _resolve_permissions(user, organization, values["permissions"])
        role.permissions.set(permissions)
        changes["permissions"] = [_label(p) for p in permissions]
    if "active" in values:
        if values["active"] is False and _current_memberships(role).exists():
            raise ValidationError("End or reassign the role's current memberships first.")
        role.is_active = bool(values["active"])
        changes["active"] = role.is_active
    role.save()
    _audit(user, organization, "ROLE_UPDATE", role, changes)
    return _role_document(role)


def _current_memberships(role):
    now = timezone.now()
    return role.memberships.filter(is_active=True).exclude(valid_to__lte=now)


def _text(value, limit, field, *, blank=False):
    if not isinstance(value, str) or len(value) > limit or (not blank and not value.strip()):
        raise ValidationError(f"{field} must be text of at most {limit} characters.")
    return value.strip()


def _membership_document(row, now):
    scope = (
        {"level": "location", "id": row.location.public_id, "name": row.location.name}
        if row.location_id
        else {"level": "site", "id": row.site.public_id, "name": row.site.name}
        if row.site_id
        else {
            "level": "unit",
            "id": row.organization_unit.public_id,
            "name": row.organization_unit.name,
        }
        if row.organization_unit_id
        else {"level": "organization", "id": None, "name": None}
    )
    return {
        "id": row.public_id,
        "user": {
            "id": row.user.public_id,
            "email": row.user.email,
            "name": row.user.get_full_name() if hasattr(row.user, "get_full_name") else "",
            "active": row.user.is_active,
        },
        "role": {"id": row.role.public_id, "code": row.role.code, "name": row.role.name},
        "scope": scope,
        "valid_from": row.valid_from,
        "valid_to": row.valid_to,
        "current": row.is_current(now) and row.role.is_active,
    }


def list_memberships(user, organization, *, query="", role=None, page=1, size=50):
    require(user, organization, "organizations.view_organizationmembership")
    rows = (
        OrganizationMembership.objects.filter(organization=organization, is_active=True)
        .select_related("user", "role", "site", "organization_unit", "location")
        .order_by("user__email", "role__code", "pk")
    )
    if query:
        rows = rows.filter(user__email__icontains=query)
    if role:
        rows = rows.filter(role__public_id=role)
    start = (page - 1) * size
    batch = list(rows[start : start + size + 1])
    now = timezone.now()
    return {
        "results": [_membership_document(row, now) for row in batch[:size]],
        "page": page,
        "has_next": len(batch) > size,
    }


def _scope_fields(organization, scope):
    level, target = (scope or {}).get("level", "organization"), (scope or {}).get("id")
    if level == "organization":
        return {}
    model, field = {
        "unit": (OrganizationUnit, "organization_unit"),
        "site": (Site, "site"),
        "location": (Location, "location"),
    }.get(level, (None, None))
    if model is None:
        raise ValidationError("Scope level must be organization, unit, site or location.")
    filters = {"location": {"site__organization": organization}}.get(
        level, {"organization": organization}
    )
    row = model.objects.filter(public_id=target, is_active=True, **filters).first()
    if row is None:
        raise ValidationError("The scope must be an active element of this organization.")
    return {field: row}


def _validity(values, current_from=None):
    def parse(name):
        value = values.get(name)
        if value in (None, ""):
            return None
        if isinstance(value, datetime):
            parsed = value
        else:
            try:
                parsed = datetime.fromisoformat(str(value))
            except ValueError as exc:
                raise ValidationError(f"{name} must be an ISO-8601 timestamp.") from exc
        if timezone.is_naive(parsed):
            raise ValidationError(f"{name} must include a UTC offset.")
        return parsed

    valid_from = parse("valid_from") if "valid_from" in values else current_from
    valid_to = parse("valid_to")
    if valid_from and valid_to and valid_to <= valid_from:
        raise ValidationError("valid_to must be after valid_from.")
    return valid_from, valid_to


@transaction.atomic
def create_membership(user, organization, values):
    require(user, organization, "organizations.add_organizationmembership")
    email = values.get("email")
    if not isinstance(email, str) or not email.strip():
        raise ValidationError("An email address is required.")
    assignee = User.objects.filter(email__iexact=email.strip()).first()
    if assignee is None or not _current_member(assignee, organization):
        raise ValidationError("No current member of this tenant has that email address.")
    if assignee.pk == user.pk:
        raise PermissionDenied("You cannot change your own access.")
    role = Role.objects.filter(public_id=values.get("role")).first()
    if role is None:
        raise ValidationError("Unknown role.")
    _assert_role_assignable(user, organization, role)
    scope = _scope_fields(organization, values.get("scope"))
    valid_from, valid_to = _validity(values)
    # Model validation (save -> full_clean) refuses a repeated role in the same scope.
    row = OrganizationMembership.objects.create(
        user=assignee,
        organization=organization,
        role=role,
        valid_from=valid_from,
        valid_to=valid_to,
        **scope,
    )
    _audit(
        user, organization, "MEMBERSHIP_CREATE", row, {"user": assignee.email, "role": role.code}
    )
    return _membership_document(row, timezone.now())


def _editable_membership(user, organization, membership_id):
    row = (
        OrganizationMembership.objects.select_for_update(of=("self",))
        .filter(public_id=membership_id, organization=organization, is_active=True)
        .select_related("user", "role", "site", "organization_unit", "location")
        .first()
    )
    if row is None:
        raise OrganizationMembership.DoesNotExist
    if row.user_id == user.pk:
        raise PermissionDenied("You cannot change your own access.")
    # Managing a membership whose role exceeds the caller's reach is itself an escalation.
    _assert_within_reach(user, organization, row.role)
    return row


@transaction.atomic
def update_membership(user, organization, membership_id, values):
    require(user, organization, "organizations.change_organizationmembership")
    row = _editable_membership(user, organization, membership_id)
    changes = {}
    if "role" in values:
        role = Role.objects.filter(public_id=values["role"]).first()
        if role is None:
            raise ValidationError("Unknown role.")
        _assert_role_assignable(user, organization, role)
        row.role = role
        changes["role"] = role.code
    if "valid_from" in values or "valid_to" in values:
        merged = {"valid_to": row.valid_to, **values}
        row.valid_from, row.valid_to = _validity(merged, row.valid_from)
        changes["valid_to"] = row.valid_to.isoformat() if row.valid_to else None
    row.save()
    _audit(user, organization, "MEMBERSHIP_UPDATE", row, changes)
    return _membership_document(row, timezone.now())


@transaction.atomic
def revoke_membership(user, organization, membership_id):
    require(user, organization, "organizations.change_organizationmembership")
    row = _editable_membership(user, organization, membership_id)
    now = timezone.now()
    if row.valid_from and row.valid_from > now:
        # A grant that has not started cannot end before it begins: withdraw it instead.
        row.is_active = False
        row.save()
    elif row.valid_to is None or row.valid_to > now:
        row.valid_to = now
        row.save()
    _audit(user, organization, "MEMBERSHIP_REVOKE", row, {"user": row.user.email})
    return _membership_document(row, now)


AUDIT_FIELDS = (
    "public_id",
    "occurred_at",
    "category",
    "action",
    "outcome",
    "actor_type",
    "object_type",
    "object_id",
    "object_repr",
    "message",
    "request_id",
)


def list_audit(user, organization, *, filters, page=1, size=50):
    """The organization's audit trail; network details and change payloads are excluded."""
    require(user, organization, "audit.view_auditevent")
    from apps.audit.models import AuditEvent

    rows = AuditEvent.objects.filter(organization=organization).select_related("actor_user")
    for field in ("category", "action", "outcome"):
        if filters.get(field):
            rows = rows.filter(**{field: filters[field]})
    if filters.get("actor"):
        rows = rows.filter(actor_user__email__iexact=filters["actor"])
    if filters.get("since"):
        rows = rows.filter(occurred_at__gte=filters["since"])
    if filters.get("until"):
        rows = rows.filter(occurred_at__lt=filters["until"])
    start = (page - 1) * size
    batch = list(rows.order_by("-occurred_at", "-id")[start : start + size + 1])
    return {
        "results": [
            {
                **{field: getattr(row, field) for field in AUDIT_FIELDS},
                "id": row.public_id,
                "actor": row.actor_user.email if row.actor_user_id else row.actor_identifier,
            }
            for row in batch[:size]
        ],
        "page": page,
        "has_next": len(batch) > size,
    }


def organization_settings(user, organization):
    require(user, organization, "organizations.view_organization")
    return {
        "id": organization.public_id,
        "code": organization.code,
        "name": organization.name,
        "description": organization.description,
        "timezone": organization.timezone,
    }


@transaction.atomic
def update_organization_settings(user, organization, values):
    require(user, organization, "organizations.change_organization")
    row = Organization.objects.select_for_update().get(pk=organization.pk)
    changes = {}
    if "name" in values:
        row.name = _text(values["name"], 200, "name")
        changes["name"] = row.name
    if "description" in values:
        row.description = _text(values["description"], 2000, "description", blank=True)
    if "timezone" in values:
        try:
            ZoneInfo(str(values["timezone"]))
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValidationError("Unknown IANA time zone.") from exc
        row.timezone = str(values["timezone"])
        changes["timezone"] = row.timezone
    row.save()
    _audit(user, row, "ORGANIZATION_UPDATE", row, changes)
    return organization_settings(user, row)


def _audit(user, organization, action, target, changes):
    AuditWriter.write(
        category="ADMINISTRATION",
        action=action,
        actor_user=user,
        organization=organization,
        object_type=type(target).__name__,
        object_id=str(target.public_id),
        object_repr=str(target)[:500],
        changes=changes,
    )
