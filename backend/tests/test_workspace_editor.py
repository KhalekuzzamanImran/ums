"""Workspace draft/publication API (UI-06) used by the dashboard editor."""

from uuid import uuid4

import pytest
from apps.audit.models import AuditEvent
from apps.organizations.models import Organization, OrganizationUnit, Site
from apps.tenancy.models import MembershipStatus, Tenant, TenantMembership
from apps.users.models import User
from apps.workspace.models import WorkspaceRevision
from apps.workspace.services import RevisionConflict, save_workspace
from django.test import override_settings
from rest_framework.test import APIClient

pytestmark = [pytest.mark.postgres, pytest.mark.django_db]

URL = "/api/v1/workspace/revisions/"
EMPTY = {"navigation": [], "dashboards": []}
enabled = override_settings(WORKSPACE_EDITOR_API_ENABLED=True)


@pytest.fixture(autouse=True)
def local_cache(settings):
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


@pytest.fixture
def scope():
    tenant = Tenant.objects.create(code="editor", name="Editor")
    organization = Organization.objects.create(tenant=tenant, code="ORG", name="Organization")
    admin = User.objects.create_superuser(email="editor-admin@example.test")
    TenantMembership.objects.create(tenant=tenant, user=admin, status=MembershipStatus.ACTIVE)
    return tenant, organization, admin


def client_for(user, tenant, organization, **extra):
    client = APIClient()
    client.force_authenticate(user)
    client.credentials(
        HTTP_X_TENANT_ID=str(tenant.public_id),
        HTTP_X_ORGANIZATION_ID=str(organization.public_id),
        **extra,
    )
    return client


@enabled
def test_draft_then_publish_keeps_revisions_distinct_and_audited(scope):
    tenant, organization, admin = scope
    client = client_for(admin, tenant, organization)
    assert client.get(URL).json() == {"latest": None, "published": None}

    draft = client.post(URL, {"definition": EMPTY, "base_version": None}, format="json")
    assert draft.status_code == 201, draft.content
    assert draft.json()["version"] == 1 and draft.json()["published_at"] is None
    state = client.get(URL).json()
    assert state["latest"]["version"] == 1 and state["published"] is None

    published = client.post(
        URL, {"definition": EMPTY, "base_version": 1, "publish": True}, format="json"
    )
    assert published.status_code == 201
    state = client.get(URL).json()
    assert state["published"]["version"] == 2 and state["latest"]["version"] == 2
    assert WorkspaceRevision.objects.filter(organization=organization).count() == 2
    actions = set(
        AuditEvent.objects.filter(organization=organization).values_list("action", flat=True)
    )
    assert {"DRAFT", "PUBLISH"} <= actions


@enabled
def test_stale_base_version_is_a_conflict_and_persists_nothing(scope):
    tenant, organization, admin = scope
    client = client_for(admin, tenant, organization)
    client.post(URL, {"definition": EMPTY, "base_version": None}, format="json")
    client.post(URL, {"definition": EMPTY, "base_version": 1}, format="json")
    stale = client.post(URL, {"definition": EMPTY, "base_version": 1}, format="json")
    assert stale.status_code == 409
    assert "2" in stale.content.decode()
    first_save = client.post(URL, {"definition": EMPTY, "base_version": None}, format="json")
    assert first_save.status_code == 409
    assert WorkspaceRevision.objects.filter(organization=organization).count() == 2


def test_service_checks_expected_version_under_the_organization_lock(scope):
    _, organization, admin = scope
    save_workspace(organization.public_id, EMPTY, actor=admin, expected_version=None)
    with pytest.raises(RevisionConflict) as conflict:
        save_workspace(organization.public_id, EMPTY, actor=admin, expected_version=None)
    assert conflict.value.latest_version == 1
    # The management command keeps its unchecked behavior.
    assert save_workspace(organization.public_id, EMPTY, actor=admin).version == 2


@enabled
def test_invalid_bindings_are_rejected_by_backend_validation(scope):
    tenant, organization, admin = scope
    widget = {
        "code": "w",
        "label": "W",
        "kind": "latest",
        "device": str(uuid4()),
        "metric": str(uuid4()),
        "x": 0,
        "y": 0,
        "width": 3,
        "height": 2,
    }
    definition = {
        "navigation": [],
        "dashboards": [{"code": "d", "label": "D", "widgets": [widget]}],
    }
    client = client_for(admin, tenant, organization)
    response = client.post(URL, {"definition": definition, "base_version": None}, format="json")
    assert response.status_code == 400
    assert client.post(URL, {"definition": [], "base_version": None}, format="json").status_code
    assert not WorkspaceRevision.objects.filter(organization=organization).exists()


@enabled
def test_non_superuser_and_non_member_and_foreign_organization_are_denied(scope):
    tenant, organization, admin = scope
    member = User.objects.create_user(email="editor-member@example.test")
    TenantMembership.objects.create(tenant=tenant, user=member, status=MembershipStatus.ACTIVE)
    assert client_for(member, tenant, organization).get(URL).status_code == 403
    assert (
        client_for(member, tenant, organization)
        .post(URL, {"definition": EMPTY, "base_version": None}, format="json")
        .status_code
        == 403
    )
    outsider = User.objects.create_superuser(email="editor-outsider@example.test")
    assert client_for(outsider, tenant, organization).get(URL).status_code == 403
    other = Tenant.objects.create(code="other-editor", name="Other")
    foreign = Organization.objects.create(tenant=other, code="F", name="Foreign")
    assert client_for(admin, tenant, foreign).get(URL).status_code == 403
    assert APIClient().get(URL).status_code == 401


@enabled
def test_revisions_are_edited_only_in_organization_context(scope):
    tenant, organization, admin = scope
    concern = OrganizationUnit.objects.create(
        organization=organization, type="CONCERN", code="C", name="Concern"
    )
    site = Site.objects.create(organization=organization, concern=concern, code="S", name="Site")
    client = client_for(admin, tenant, organization, HTTP_X_SITE_ID=str(site.public_id))
    assert client.get(URL).status_code == 403


def test_route_is_hidden_while_its_release_switch_is_off(scope):
    tenant, organization, admin = scope
    assert client_for(admin, tenant, organization).get(URL).status_code == 404
