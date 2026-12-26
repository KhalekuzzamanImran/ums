"""Organization administration (UI-14): least privilege, no escalation, fail-closed revocation."""

from datetime import timedelta

import pytest
from apps.audit.models import AuditEvent
from apps.organizations.models import (
    Organization,
    OrganizationMembership,
    OrganizationUnit,
    Role,
    Site,
)
from apps.organizations.services.access import PermissionService
from apps.tenancy.models import MembershipStatus, TenantMembership
from apps.users.models import User
from django.contrib.auth.models import Permission
from django.utils import timezone
from rest_framework.test import APIClient

from .test_worker_tenant_scope import resources as resources

BASE = "/api/v1/admin/"
ADMIN_PERMISSIONS = (
    "view_role",
    "add_role",
    "change_role",
    "view_organizationmembership",
    "add_organizationmembership",
    "change_organizationmembership",
    "view_auditevent",
    "view_organization",
    "change_organization",
    "view_device",
)


def _role(org, code, *codenames, system=False):
    role = Role.objects.create(organization=org, code=code, name=code.title(), is_system=system)
    role.permissions.set(Permission.objects.filter(codename__in=codenames))
    return role


def _member(tenant, email):
    user = User.objects.create_user(email=email)
    TenantMembership.objects.create(tenant=tenant, user=user, status=MembershipStatus.ACTIVE)
    return user


@pytest.fixture
def org_admin(resources, settings):
    settings.TENANT_ADMIN_API_ENABLED = True
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    (tenant, other), (endpoint, _) = resources
    org, site = endpoint.device.organization, endpoint.device.site
    admin_role = _role(org, "ORG_ADMIN", *ADMIN_PERMISSIONS)
    reader = _role(org, "READER", "view_device")
    powerful = _role(org, "OPERATOR", "view_device", "change_device")
    manager = _member(tenant, "manager@example.test")
    OrganizationMembership.objects.create(user=manager, organization=org, role=admin_role)
    target = _member(tenant, "target@example.test")
    client = APIClient()
    client.force_authenticate(manager)
    headers = {
        "HTTP_X_TENANT_ID": str(tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(org.public_id),
    }
    return {
        "tenant": tenant,
        "other": other,
        "org": org,
        "site": site,
        "manager": manager,
        "target": target,
        "admin_role": admin_role,
        "reader": reader,
        "powerful": powerful,
        "client": client,
        "headers": headers,
    }


def _call(ctx, method, route, data=None, client=None, **extra):
    client = client or ctx["client"]
    return getattr(client, method)(BASE + route, data, format="json", **ctx["headers"], **extra)


@pytest.mark.django_db
def test_assignable_permissions_are_the_callers_own_tenant_domain_permissions(org_admin):
    body = _call(org_admin, "get", "permissions/").json()
    codes = {row["code"] for row in body["results"]}
    assert "devices.view_device" in codes and "organizations.add_role" in codes
    # Not held, or outside the tenant domain: never offered.
    assert "devices.change_device" not in codes
    assert not any(
        code.split(".")[0] in {"users", "tenancy", "licensing", "auth"} for code in codes
    )


@pytest.mark.django_db
def test_roles_cannot_exceed_the_callers_permissions(org_admin):
    created = _call(
        org_admin,
        "post",
        "roles/",
        {"code": "viewer", "name": "Viewer", "permissions": ["devices.view_device"]},
    )
    assert created.status_code == 201, created.content
    assert created.json()["permissions"] == ["devices.view_device"]
    for permissions in (["devices.change_device"], ["users.add_user"], ["no.such_permission"]):
        denied = _call(
            org_admin,
            "post",
            "roles/",
            {"code": "x" + str(len(permissions[0])), "name": "X", "permissions": permissions},
        )
        assert denied.status_code == 403, permissions
    assert (
        _call(org_admin, "post", "roles/", {"code": "VIEWER", "name": "Again"}).status_code == 400
    )
    # Editing a role whose permissions exceed the caller's reach is refused too.
    role_id = org_admin["powerful"].public_id
    assert _call(org_admin, "patch", f"roles/{role_id}/", {"name": "Renamed"}).status_code == 403
    system = _role(org_admin["org"], "PLATFORM", "view_device", system=True)
    assert _call(org_admin, "patch", f"roles/{system.public_id}/", {"name": "N"}).status_code == 403
    assert AuditEvent.objects.filter(category="ADMINISTRATION", action="ROLE_CREATE").count() == 1
    listed = {row["code"] for row in _call(org_admin, "get", "roles/").json()["results"]}
    assert {"ORG_ADMIN", "READER", "OPERATOR", "VIEWER"} <= listed


@pytest.mark.django_db
def test_membership_lifecycle_grants_and_revokes_access_fail_closed(org_admin):
    org, site, target = org_admin["org"], org_admin["site"], org_admin["target"]
    created = _call(
        org_admin,
        "post",
        "memberships/",
        {
            "email": "TARGET@example.test",
            "role": str(org_admin["reader"].public_id),
            "scope": {"level": "site", "id": str(site.public_id)},
        },
    )
    assert created.status_code == 201, created.content
    membership = created.json()
    assert membership["scope"]["level"] == "site" and membership["current"] is True
    assert PermissionService.grants(target, org, "devices.view_device").exists()
    listed = _call(org_admin, "get", "memberships/", {"q": "target"}).json()["results"]
    assert [row["user"]["email"] for row in listed] == ["target@example.test"]

    # Escalation, outsiders, self-service and foreign scopes are refused.
    assert (
        _call(
            org_admin,
            "post",
            "memberships/",
            {"email": target.email, "role": str(org_admin["powerful"].public_id)},
        ).status_code
        == 403
    )
    User.objects.create_user(email="stranger@example.test")
    stranger = _call(
        org_admin,
        "post",
        "memberships/",
        {"email": "stranger@example.test", "role": str(org_admin["reader"].public_id)},
    )
    assert stranger.status_code == 400
    self_grant = _call(
        org_admin,
        "post",
        "memberships/",
        {"email": org_admin["manager"].email, "role": str(org_admin["reader"].public_id)},
    )
    assert self_grant.status_code == 403
    other_org = Organization.objects.create(code="other-org", name="Other", tenant=org.tenant)
    other_site = Site.objects.create(
        organization=other_org,
        concern=OrganizationUnit.objects.create(
            organization=other_org, type="CONCERN", code="OC", name="Other concern"
        ),
        code="OS",
        name="Other site",
    )
    foreign = _call(
        org_admin,
        "post",
        "memberships/",
        {
            "email": target.email,
            "role": str(org_admin["reader"].public_id),
            "scope": {"level": "site", "id": str(other_site.public_id)},
        },
    )
    assert foreign.status_code == 400

    # Revocation ends access immediately and keeps the record.
    revoked = _call(org_admin, "post", f"memberships/{membership['id']}/revoke/")
    assert revoked.status_code == 200 and revoked.json()["current"] is False
    assert not PermissionService.grants(target, org, "devices.view_device").exists()
    row = OrganizationMembership.objects.get(public_id=membership["id"])
    assert row.valid_to is not None and row.valid_to <= timezone.now()
    actions = set(
        AuditEvent.objects.filter(category="ADMINISTRATION").values_list("action", flat=True)
    )
    assert {"MEMBERSHIP_CREATE", "MEMBERSHIP_REVOKE"} <= actions
    # Callers cannot revoke their own access.
    own = OrganizationMembership.objects.get(user=org_admin["manager"])
    assert _call(org_admin, "post", f"memberships/{own.public_id}/revoke/").status_code == 403


@pytest.mark.django_db
def test_future_grants_are_withdrawn_and_validity_is_checked(org_admin):
    start = timezone.now() + timedelta(days=1)
    created = _call(
        org_admin,
        "post",
        "memberships/",
        {
            "email": org_admin["target"].email,
            "role": str(org_admin["reader"].public_id),
            "valid_from": start.isoformat(),
        },
    ).json()
    assert created["current"] is False
    bad = _call(
        org_admin,
        "patch",
        f"memberships/{created['id']}/",
        {"valid_to": (start - timedelta(hours=1)).isoformat()},
    )
    assert bad.status_code == 400
    assert _call(org_admin, "post", f"memberships/{created['id']}/revoke/").status_code == 200
    assert OrganizationMembership.objects.get(public_id=created["id"]).is_active is False


@pytest.mark.django_db
def test_administration_requires_organization_wide_grants(org_admin, settings):
    org, site, tenant = org_admin["org"], org_admin["site"], org_admin["tenant"]
    site_admin = _member(tenant, "site-admin@example.test")
    OrganizationMembership.objects.create(
        user=site_admin, organization=org, site=site, role=org_admin["admin_role"]
    )
    client = APIClient()
    client.force_authenticate(site_admin)
    for route in ("permissions/", "roles/", "memberships/", "audit/", "organization/"):
        assert _call(org_admin, "get", route, client=client).status_code == 403, route
    viewer = _member(tenant, "membership-viewer@example.test")
    OrganizationMembership.objects.create(
        user=viewer,
        organization=org,
        role=_role(org, "MEMBERSHIP_VIEWER", "view_organizationmembership"),
    )
    client.force_authenticate(viewer)
    assert _call(org_admin, "get", "memberships/", client=client).status_code == 200
    created = _call(
        org_admin,
        "post",
        "memberships/",
        {"email": org_admin["target"].email, "role": str(org_admin["reader"].public_id)},
        client=client,
    )
    assert created.status_code == 403
    outsider = User.objects.create_user(email="admin-outsider@example.test")
    client.force_authenticate(outsider)
    assert _call(org_admin, "get", "roles/", client=client).status_code == 403
    assert _call(org_admin, "get", "roles/", HTTP_X_SITE_ID=str(site.public_id)).status_code == 400
    settings.TENANT_ADMIN_API_ENABLED = False
    assert _call(org_admin, "get", "roles/").status_code == 404


@pytest.mark.django_db
def test_audit_and_settings_are_organization_scoped_and_minimal(org_admin):
    org = org_admin["org"]
    other = Organization.objects.create(code="audit-other", name="Other", tenant=org.tenant)
    AuditEvent.objects.create(
        occurred_at=timezone.now(),
        organization=other,
        category="ADMINISTRATION",
        action="ROLE_CREATE",
        outcome="SUCCESS",
        object_type="Role",
        object_id="foreign",
    )
    assert _call(org_admin, "patch", "organization/", {"timezone": "Asia/Dhaka"}).status_code == 200
    assert _call(org_admin, "patch", "organization/", {"timezone": "Mars/Base"}).status_code == 400
    assert _call(org_admin, "patch", "organization/", {"name": " "}).status_code == 400
    assert _call(org_admin, "patch", "organization/", {"code": "renamed"}).status_code == 400
    assert _call(org_admin, "get", "organization/").json()["timezone"] == "Asia/Dhaka"
    events = _call(org_admin, "get", "audit/", {"category": "ADMINISTRATION"}).json()["results"]
    assert [event["action"] for event in events] == ["ORGANIZATION_UPDATE"]
    assert events[0]["actor"] == org_admin["manager"].email
    assert not {"source_ip", "user_agent", "changes", "metadata"} & set(events[0])
    assert _call(org_admin, "get", "audit/", {"page": 0}).status_code == 400
