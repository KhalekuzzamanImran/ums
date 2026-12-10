"""Mounted invitation lifecycle and PostgreSQL concurrency checks."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from apps.audit.models import AuditEvent
from apps.organizations.models import OrganizationMembership, UserInvitation
from apps.organizations.services.invitation_delivery import OUTBOX
from apps.tenancy.models import TenantMembership
from apps.users.models import User
from django.contrib.auth.models import Permission
from django.db import connection, connections
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone
from rest_framework.test import APIClient

from .test_tenant_admin import _member, _role
from .test_worker_tenant_scope import resources as resources

pytestmark = [pytest.mark.postgres, pytest.mark.django_db(transaction=True)]
ADMIN = "/api/v1/admin/invitations/"
AUTH = "/api/v1/auth/invitations/"
EMAIL = "invitee@example.test"
PASSWORD = uuid4().hex


@pytest.fixture
def setup(resources, settings):
    settings.TENANT_INVITATIONS_API_ENABLED = True
    settings.TENANT_INVITATION_DELIVERY = "synthetic"
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.dummy.DummyCache"}}
    (tenant, foreign_tenant), (endpoint, foreign_endpoint) = resources
    org, foreign_org = endpoint.device.organization, foreign_endpoint.device.organization
    manager = _member(tenant, "inviter@example.test")
    role = _role(
        org,
        "INVITER",
        "add_userinvitation",
        "view_userinvitation",
        "change_userinvitation",
        "add_organizationmembership",
        "view_device",
    )
    grant = OrganizationMembership.objects.create(user=manager, organization=org, role=role)
    client = APIClient()
    client.force_authenticate(manager)
    client.credentials(
        HTTP_X_TENANT_ID=str(tenant.public_id), HTTP_X_ORGANIZATION_ID=str(org.public_id)
    )
    reader = _role(org, "READER", "view_device")
    OUTBOX.clear()
    yield client, reader, grant, foreign_tenant, foreign_org
    OUTBOX.clear()


def issue(setup, **overrides):
    client, reader, *_ = setup
    response = client.post(
        ADMIN, {"email": EMAIL, "role": str(reader.public_id), **overrides}, format="json"
    )
    assert response.status_code == 201, response.json()
    token = parse_qs(urlsplit(OUTBOX[-1]["link"]).fragment)["token"][0]
    return response.json()["id"], token


def accept(token, **fields):
    return APIClient().post(
        AUTH + "accept/", {"token": token, "password": PASSWORD, **fields}, format="json"
    )


def test_pending_activation_and_replay(setup):
    client, _, grant, *_ = setup
    invitation_id, token = issue(
        setup, scope={"level": "site", "id": str(grant.organization.sites.get().public_id)}
    )
    invitee = User.objects.get(email=EMAIL)
    row = UserInvitation.objects.get(public_id=invitation_id)
    assert not invitee.is_active and not invitee.has_usable_password()
    assert not TenantMembership.objects.filter(user=invitee).exists()
    assert token not in row.token_digest
    assert timedelta(hours=23, minutes=59) < row.expires_at - row.created_at <= timedelta(hours=24)
    for path in (ADMIN, f"{ADMIN}{invitation_id}/"):
        response = client.get(path)
        assert response.status_code == 200 and "no-store" in response["Cache-Control"]
        assert token not in response.content.decode() and "token_digest" not in response.json()
    preview = APIClient().post(AUTH + "preview/", {"token": token}, format="json")
    assert preview.json()["account"] == "new"
    assert accept(token, password=uuid4().hex[:4]).status_code == 400
    assert accept(token, first_name="Avery").status_code == 200
    invitee.refresh_from_db()
    assert invitee.is_active and invitee.first_name == "Avery" and invitee.check_password(PASSWORD)
    assert (
        OrganizationMembership.objects.get(user=invitee).site_id
        == grant.organization.sites.get().pk
    )
    assert accept(token).status_code == 404
    assert (
        AuditEvent.objects.filter(object_id=invitation_id, action__startswith="INVITATION_").count()
        == 2
    )


def test_expiry_resend_and_revocation(setup):
    client, *_ = setup
    invitation_id, old_token = issue(setup)
    UserInvitation.objects.filter(public_id=invitation_id).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    assert accept(old_token).status_code == 404
    assert client.get(ADMIN, {"status": "EXPIRED"}).json()["results"][0]["id"] == invitation_id
    resent = client.post(f"{ADMIN}{invitation_id}/resend/")
    assert resent.status_code == 201
    new_token = parse_qs(urlsplit(OUTBOX[-1]["link"]).fragment)["token"][0]
    assert old_token != new_token and accept(old_token).status_code == 404
    assert client.post(f"{ADMIN}{resent.json()['id']}/revoke/").json()["status"] == "REVOKED"
    assert accept(new_token).status_code == 404


def test_cross_tenant_disclosure_and_escalation(setup):
    client, reader, grant, foreign_tenant, foreign_org = setup
    invitation_id, _ = issue(setup)
    powerful = _role(grant.organization, "POWERFUL", "change_device")
    offered = {role["id"] for role in client.get(ADMIN + "roles/").json()["results"]}
    assert offered == {str(reader.public_id), str(grant.role.public_id)}
    for body, code in [
        ({"role": str(powerful.public_id)}, 403),
        (
            {
                "role": str(reader.public_id),
                "scope": {"level": "site", "id": str(foreign_org.sites.get().public_id)},
            },
            400,
        ),
    ]:
        assert (
            client.post(
                ADMIN, {"email": "forbidden@example.test", **body}, format="json"
            ).status_code
            == code
        )
    assert not User.objects.filter(email="forbidden@example.test").exists()
    outsider = _member(foreign_tenant, "other@example.test")
    outsider_role = _role(foreign_org, "REVIEW", "view_userinvitation")
    OrganizationMembership.objects.create(
        user=outsider, organization=foreign_org, role=outsider_role
    )
    other = APIClient()
    other.force_authenticate(outsider)
    headers = {
        "HTTP_X_TENANT_ID": str(foreign_tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(foreign_org.public_id),
    }
    assert other.get(f"{ADMIN}{invitation_id}/", **headers).status_code == 404
    assert other.get(ADMIN, **headers).json()["results"] == []


def test_inviter_permission_revocation_blocks_acceptance(setup):
    _, _, grant, *_ = setup
    _, token = issue(setup)
    grant.role.permissions.remove(
        Permission.objects.get(content_type__app_label="devices", codename="view_device")
    )
    assert accept(token).status_code == 404
    assert not User.objects.get(email=EMAIL).is_active


def test_existing_identity_keeps_its_password_and_other_membership(setup):
    _, _, _, foreign_tenant, _ = setup
    existing = _member(foreign_tenant, EMAIL)
    existing.set_password(PASSWORD)
    existing.first_name = "Original"
    existing.save()
    saved_hash = existing.password
    _, token = issue(setup)
    assert accept(token, password=uuid4().hex).status_code == 403
    assert accept(token, first_name="Overwrite attempt").status_code == 200
    existing.refresh_from_db()
    assert existing.password == saved_hash and existing.first_name == "Original"
    assert TenantMembership.objects.filter(user=existing).count() == 2


def test_concurrent_acceptance_has_one_winner(setup):
    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row locks.")
    _, token = issue(setup)
    start = Barrier(2)

    def attempt():
        try:
            start.wait(timeout=10)
            return accept(token).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: attempt(), range(2)))
    assert sorted(outcomes) == [200, 404]
    assert OrganizationMembership.objects.filter(user__email=EMAIL).count() == 1


def test_switch_off_and_delivery_failure_roll_back(setup, settings):
    client, reader, *_ = setup
    form = {"email": EMAIL, "role": str(reader.public_id)}
    settings.TENANT_INVITATIONS_API_ENABLED = False
    assert client.post(ADMIN, form, format="json").status_code == 404
    assert accept("a" * 43).status_code == 404
    settings.TENANT_INVITATIONS_API_ENABLED = True
    settings.TENANT_INVITATION_DELIVERY = "none"
    assert client.post(ADMIN, form, format="json").status_code == 503
    assert not User.objects.filter(email=EMAIL).exists()
    assert not OUTBOX


def test_manual_link_is_returned_once(setup, settings):
    client, reader, *_ = setup
    settings.TENANT_INVITATION_DELIVERY = "manual"
    response = client.post(ADMIN, {"email": EMAIL, "role": str(reader.public_id)}, format="json")
    assert response.status_code == 201
    body = response.json()
    assert urlsplit(body["activation_link"]).fragment.startswith("token=")
    assert "no-store" in response["Cache-Control"]
    assert "activation_link" not in client.get(f"{ADMIN}{body['id']}/").json()
    assert not OUTBOX


def test_migration_preserves_existing_identity_and_tenant_membership(setup):
    _, _, grant, *_ = setup
    account = User.objects.get(pk=grant.user_id)
    original = (account.email, account.password, account.is_active)
    executor = MigrationExecutor(connection)
    try:
        executor.migrate([("organizations", "0004_organizationmembership_location_and_more")])
        assert UserInvitation._meta.db_table not in connection.introspection.table_names()
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
    account.refresh_from_db()
    assert (account.email, account.password, account.is_active) == original
    assert TenantMembership.objects.filter(user=account, tenant=grant.organization.tenant).exists()
    assert OrganizationMembership.objects.filter(pk=grant.pk).exists()
    assert not UserInvitation.objects.exists()
