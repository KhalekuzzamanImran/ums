"""Identity-scoped tenant discovery (UI-05) for the platform frontend."""

from datetime import timedelta

import pytest
from apps.organizations.models import Organization
from apps.tenancy.models import MembershipStatus, Tenant, TenantMembership, TenantStatus
from apps.users.models import User
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

pytestmark = [pytest.mark.postgres, pytest.mark.django_db]

URL = "/api/v1/auth/me/tenants/"
enabled = override_settings(TENANT_DISCOVERY_API_ENABLED=True, WORKSPACE_API_ENABLED=True)


def bearer(user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")
    return client


def member(user, tenant, **fields):
    fields.setdefault("status", MembershipStatus.ACTIVE)
    return TenantMembership.objects.create(tenant=tenant, user=user, **fields)


def listed(response):
    assert response.status_code == 200, response.content
    return [row["code"] for row in response.json()["tenants"]]


@pytest.fixture(autouse=True)
def local_cache(settings):
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


@pytest.fixture
def tenants():
    return {
        code: Tenant.objects.create(code=code, name=name)
        for code, name in (("alpha", "Alpha Group"), ("beta", "Beta Mills"), ("gamma", "Gamma"))
    }


@enabled
def test_single_tenant_user_sees_exactly_its_tenant_with_minimal_fields(tenants):
    user = User.objects.create_user(email="single@example.test")
    member(user, tenants["alpha"])
    response = bearer(user).get(URL)
    assert response.json() == {
        "tenants": [
            {"public_id": str(tenants["alpha"].public_id), "code": "alpha", "name": "Alpha Group"}
        ],
        "truncated": False,
    }
    assert response["Cache-Control"] == "no-store"


@enabled
def test_multiple_tenant_user_sees_all_current_memberships_ordered_by_name(tenants):
    user = User.objects.create_user(email="multi@example.test")
    member(user, tenants["beta"])
    member(user, tenants["alpha"])
    assert listed(bearer(user).get(URL)) == ["alpha", "beta"]


@enabled
def test_expired_future_and_revoked_memberships_are_not_listed(tenants):
    user = User.objects.create_user(email="validity@example.test")
    now = timezone.now()
    member(user, tenants["alpha"], valid_to=now - timedelta(minutes=1))
    member(user, tenants["beta"], valid_from=now + timedelta(days=1))
    member(user, tenants["gamma"], status=MembershipStatus.INACTIVE)
    assert listed(bearer(user).get(URL)) == []
    TenantMembership.objects.filter(user=user, tenant=tenants["alpha"]).update(
        valid_from=now - timedelta(days=1), valid_to=now + timedelta(days=1)
    )
    assert listed(bearer(user).get(URL)) == ["alpha"]


@enabled
def test_suspended_tenant_is_not_listed(tenants):
    user = User.objects.create_user(email="suspended@example.test")
    member(user, tenants["alpha"])
    tenants["alpha"].status = TenantStatus.SUSPENDED
    tenants["alpha"].save()
    assert listed(bearer(user).get(URL)) == []


@enabled
def test_inactive_user_and_unauthenticated_requests_are_rejected(tenants):
    user = User.objects.create_user(email="inactive@example.test")
    member(user, tenants["alpha"])
    client = bearer(user)
    user.is_active = False
    user.save()
    assert client.get(URL).status_code == 401
    assert APIClient().get(URL).status_code == 401


@enabled
def test_platform_administrator_follows_membership_semantics(tenants):
    admin = User.objects.create_superuser(email="platform@example.test")
    # Tenant-scoped APIs grant superusers no implicit tenant access, so neither does discovery.
    assert listed(bearer(admin).get(URL)) == []
    member(admin, tenants["gamma"])
    assert listed(bearer(admin).get(URL)) == ["gamma"]


@enabled
def test_listing_is_isolated_and_grants_no_tenant_access(tenants):
    user = User.objects.create_user(email="isolated@example.test")
    other = User.objects.create_user(email="other@example.test")
    member(user, tenants["alpha"])
    member(other, tenants["beta"])
    Organization.objects.create(tenant=tenants["beta"], code="BETA", name="Beta Org")
    client = bearer(user)
    body = client.get(URL).json()
    assert [row["code"] for row in body["tenants"]] == ["alpha"]
    assert "beta" not in str(body) and "Beta" not in str(body)
    # Selecting an undiscovered tenant is still denied by tenant-scoped authorization.
    denied = client.get("/api/v1/organizations/", HTTP_X_TENANT_ID=str(tenants["beta"].public_id))
    assert denied.status_code == 403
    allowed = client.get("/api/v1/organizations/", HTTP_X_TENANT_ID=str(tenants["alpha"].public_id))
    assert allowed.status_code == 200


@enabled
def test_listing_ignores_a_supplied_tenant_header(tenants):
    user = User.objects.create_user(email="header@example.test")
    member(user, tenants["alpha"])
    response = bearer(user).get(URL, HTTP_X_TENANT_ID=str(tenants["beta"].public_id))
    assert listed(response) == ["alpha"]


@enabled
def test_listing_is_bounded_with_explicit_truncation(monkeypatch, tenants):
    monkeypatch.setattr("api.v1.auth.views.TENANT_DISCOVERY_LIMIT", 2)
    user = User.objects.create_user(email="bounded@example.test")
    for tenant in tenants.values():
        member(user, tenant)
    body = bearer(user).get(URL).json()
    assert [row["code"] for row in body["tenants"]] == ["alpha", "beta"]
    assert body["truncated"] is True


def test_route_is_hidden_while_its_release_switch_is_off(tenants):
    user = User.objects.create_user(email="switch@example.test")
    member(user, tenants["alpha"])
    assert bearer(user).get(URL).status_code == 404
