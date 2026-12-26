from datetime import timedelta

import pytest
from apps.audit.models import AuditEvent
from apps.organizations.models import (
    Location,
    Organization,
    OrganizationMembership,
    OrganizationUnit,
    Role,
    Site,
)
from apps.tenancy.models import MembershipStatus, Tenant, TenantMembership, TenantStatus
from apps.tenancy.services import map_organizations, set_membership
from apps.users.models import User
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

pytestmark = [pytest.mark.postgres, pytest.mark.django_db]


@pytest.fixture
def tenant_data():
    tenant = Tenant.objects.create(code="tenant-one", name="One")
    other = Tenant.objects.create(code="tenant-two", name="Two")
    org = Organization.objects.create(tenant=tenant, code="ORG", name="Organization")
    foreign = Organization.objects.create(tenant=other, code="OTHER", name="Other")
    user = User.objects.create_user(email="test@example.com")
    member = TenantMembership.objects.create(
        tenant=tenant, user=user, status=MembershipStatus.ACTIVE
    )
    return tenant, other, org, foreign, user, member


def test_membership_constraints_and_multiple_tenants(tenant_data):
    tenant, other, _, _, user, member = tenant_data
    TenantMembership.objects.create(tenant=other, user=user)
    with pytest.raises(IntegrityError), transaction.atomic():
        TenantMembership.objects.create(tenant=tenant, user=user)
    now = timezone.now()
    with pytest.raises(IntegrityError), transaction.atomic():
        TenantMembership.objects.filter(pk=member.pk).update(valid_from=now, valid_to=now)


def test_membership_activation_is_audited_and_suspended_tenant_is_denied(tenant_data):
    tenant, _, _, _, user, _ = tenant_data
    actor = User.objects.create_superuser(email="platform@example.com")
    set_membership(
        tenant_id=tenant.public_id, user_id=user.pk, status=MembershipStatus.INACTIVE, actor=actor
    )
    assert AuditEvent.objects.filter(actor_user=actor, action="SET_MEMBERSHIP").exists()
    tenant.status = TenantStatus.SUSPENDED
    tenant.save()
    with pytest.raises(ValidationError, match="active tenant"):
        set_membership(
            tenant_id=tenant.public_id, user_id=user.pk, status=MembershipStatus.ACTIVE, actor=actor
        )


def test_mapping_requires_complete_input_and_preserves_records(tenant_data):
    tenant, other, _, _, _, _ = tenant_data
    actor = User.objects.create_superuser(email="mapper@example.com")
    org = Organization.objects.create(code="UNMAPPED", name="Unmapped")

    def row(target):
        return {"organization_id": str(org.public_id), "tenant_id": str(target.public_id)}

    with pytest.raises(ValidationError, match="Unmapped"):
        map_organizations([])
    with pytest.raises(ValidationError, match="Duplicate"):
        map_organizations([row(tenant), row(tenant)])
    assert map_organizations([row(tenant)])
    org.refresh_from_db()
    assert org.tenant_id is None
    assert map_organizations([row(tenant)], apply=True, actor=actor)
    org.refresh_from_db()
    assert org.tenant_id == tenant.pk
    assert map_organizations([row(tenant)], apply=True, actor=actor) == []
    with pytest.raises(ValidationError, match="Reassignment"):
        map_organizations([row(other)], apply=True, actor=actor)
    assert AuditEvent.objects.filter(organization=org, actor_user=actor).count() == 1


@pytest.fixture
def client():
    with override_settings(
        CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    ):
        yield APIClient()


def test_tenant_context_requires_current_membership_and_mapped_organization(client, tenant_data):
    tenant, other, _, foreign, user, member = tenant_data
    client.force_authenticate(user=user)
    url = reverse("location-list")
    headers = {
        "HTTP_X_TENANT_ID": str(tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(foreign.public_id),
    }
    assert client.get(url, **headers).status_code == 403
    headers["HTTP_X_TENANT_ID"] = str(other.public_id)
    assert client.get(url, **headers).status_code == 403
    member.valid_to = timezone.now() - timedelta(seconds=1)
    member.save(update_fields=["valid_to"])
    assert (
        client.get(reverse("organization-list"), HTTP_X_TENANT_ID=str(tenant.public_id)).status_code
        == 403
    )
    member.valid_to = None
    member.save(update_fields=["valid_to"])
    unmapped = Organization.objects.create(code="LEGACY", name="Legacy")
    headers.update(
        HTTP_X_TENANT_ID=str(tenant.public_id), HTTP_X_ORGANIZATION_ID=str(unmapped.public_id)
    )
    assert client.get(url, **headers).status_code == 403


def test_action_grants_filter_reads_and_writes_by_site(client, tenant_data):
    tenant, _, org, foreign, user, _ = tenant_data
    concern = OrganizationUnit.objects.create(
        organization=org, code="C", name="Concern", type="CONCERN"
    )
    a = Site.objects.create(organization=org, concern=concern, code="A", name="A")
    b = Site.objects.create(organization=org, concern=concern, code="B", name="B")
    foreign_concern = OrganizationUnit.objects.create(
        organization=foreign, code="C", name="Other", type="CONCERN"
    )
    c = Site.objects.create(organization=foreign, concern=foreign_concern, code="C", name="C")
    locations = [
        Location.objects.create(site=site, code="LOC", name=site.name) for site in (a, b, c)
    ]
    writer = Role.objects.create(organization=org, code="WRITER", name="Writer")
    reader = Role.objects.create(organization=org, code="READER", name="Reader")
    writer.permissions.set(
        Permission.objects.filter(
            content_type__app_label="organizations", codename__endswith="_location"
        )
    )
    reader.permissions.set(
        Permission.objects.filter(content_type__app_label="organizations", codename="view_location")
    )
    OrganizationMembership.objects.create(user=user, organization=org, site=a, role=writer)
    OrganizationMembership.objects.create(user=user, organization=org, site=b, role=reader)
    client.force_authenticate(user=user)
    headers = {
        "HTTP_X_TENANT_ID": str(tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(org.public_id),
    }
    url = reverse("location-list")
    result = client.get(url, **headers)
    assert result.status_code == 200
    assert {item["public_id"] for item in result.data["results"]} == {
        str(loc.public_id) for loc in locations[:2]
    }
    for page, expected in enumerate(locations[:2], start=1):
        response = client.get(url, {"page_size": 1, "page": page}, **headers)
        assert response.status_code == 200
        assert response.data["count"] == 2
        assert [row["public_id"] for row in response.data["results"]] == [str(expected.public_id)]
    scoped = client.get(url, {"page_size": 1}, HTTP_X_SITE_ID=str(b.public_id), **headers)
    assert scoped.data["count"] == 1
    assert scoped.data["results"][0]["public_id"] == str(locations[1].public_id)
    for site, location in zip((b, c), locations[1:], strict=True):
        detail = reverse("location-detail", args=[location.public_id])
        assert (
            client.patch(detail, {"name": "Forbidden"}, format="json", **headers).status_code == 404
        )
        assert client.delete(detail, **headers).status_code == 404
        payload = {"site_id": str(site.public_id), "name": "Forbidden", "code": "NEW"}
        assert client.post(url, payload, format="json", **headers).status_code == 400
    detail = reverse("location-detail", args=[locations[0].public_id])
    assert client.patch(detail, {"name": "Allowed"}, format="json", **headers).status_code == 200
    assert (
        client.get(reverse("location-detail", args=[locations[2].public_id]), **headers).status_code
        == 404
    )


def test_hierarchy_cycle_is_rejected(client, tenant_data):
    tenant, _, org, _, user, _ = tenant_data
    role = Role.objects.create(organization=org, code="MANAGER", name="Manager")
    role.permissions.add(
        Permission.objects.get(
            content_type__app_label="organizations", codename="change_organizationunit"
        )
    )
    OrganizationMembership.objects.create(user=user, organization=org, role=role)
    parent = OrganizationUnit.objects.create(
        organization=org, code="P", name="Parent", type="GROUP"
    )
    child = OrganizationUnit.objects.create(
        organization=org, code="C", name="Child", type="GROUP", parent_unit=parent
    )
    client.force_authenticate(user=user)
    response = client.patch(
        reverse("organization-unit-detail", args=[parent.public_id]),
        {"parent_unit_id": str(child.public_id)},
        format="json",
        HTTP_X_TENANT_ID=str(tenant.public_id),
        HTTP_X_ORGANIZATION_ID=str(org.public_id),
    )
    assert response.status_code == 400
    parent.refresh_from_db()
    assert parent.parent_unit_id is None
    parent.parent_unit = child
    with pytest.raises(ValidationError, match="cannot contain cycles"):
        parent.save()


def test_hierarchy_grants_union_and_device_write_scope(client, tenant_data):
    from apps.catalog.models import DeviceModel, DeviceType, Manufacturer
    from apps.devices.models import Device

    tenant, other, org, foreign, user, _ = tenant_data
    TenantMembership.objects.create(tenant=other, user=user, status=MembershipStatus.ACTIVE)
    sibling_org = Organization.objects.create(tenant=tenant, code="SECOND", name="Second")
    group = OrganizationUnit.objects.create(organization=org, code="G", name="Group", type="GROUP")
    concern = OrganizationUnit.objects.create(
        organization=org, code="C", name="Concern", type="CONCERN", parent_unit=group
    )
    sibling = OrganizationUnit.objects.create(
        organization=org, code="S", name="Sibling", type="CONCERN"
    )
    a = Site.objects.create(organization=org, concern=concern, code="A", name="A")
    b = Site.objects.create(organization=org, concern=sibling, code="B", name="B")
    building = Location.objects.create(site=b, code="BUILD", name="Building")
    floor = Location.objects.create(site=b, code="FLOOR", name="Floor", parent_location=building)
    room = Location.objects.create(site=b, code="ROOM", name="Room", parent_location=floor)
    other_floor = Location.objects.create(
        site=b, code="OTHER", name="Other floor", parent_location=building
    )
    model = DeviceModel.objects.create(
        manufacturer=Manufacturer.objects.create(code="M", name="Manufacturer"),
        device_type=DeviceType.objects.create(code="T", name="Type"),
        model_number="1",
        name="Model",
    )
    role = Role.objects.create(organization=org, code="DEVICE", name="Device manager")
    role.permissions.set(Permission.objects.filter(content_type__app_label="devices"))
    OrganizationMembership.objects.create(
        user=user, organization=org, organization_unit=group, role=role
    )
    OrganizationMembership.objects.create(user=user, organization=org, location=floor, role=role)
    allowed = Device.objects.create(
        organization=org, site=b, location=room, device_model=model, code="D", name="D"
    )
    outside = Device.objects.create(
        organization=org, site=b, location=other_floor, device_model=model, code="X", name="X"
    )
    inherited = Device.objects.create(
        organization=org, site=a, device_model=model, code="I", name="I"
    )
    client.force_authenticate(user=user)
    headers = {
        "HTTP_X_TENANT_ID": str(tenant.public_id),
        "HTTP_X_ORGANIZATION_ID": str(org.public_id),
    }
    result = client.get(reverse("device-list"), **headers)
    assert {item["public_id"] for item in result.data["results"]} == {
        str(allowed.public_id),
        str(inherited.public_id),
    }
    assert (
        client.get(reverse("device-detail", args=[outside.public_id]), **headers).status_code == 404
    )
    detail = reverse("device-detail", args=[allowed.public_id])
    for target in (building, other_floor):
        assert (
            client.patch(
                detail, {"location_id": str(target.public_id)}, format="json", **headers
            ).status_code
            == 400
        )
    assert client.patch(detail, {"name": "Updated"}, format="json", **headers).status_code == 200
    target = {
        "site_id": str(b.public_id),
        "device_model_id": str(model.public_id),
        "code": "NEW",
        "name": "New",
    }
    assert client.post(reverse("device-list"), target, format="json", **headers).status_code == 400
    target["location_id"] = str(room.public_id)
    assert client.post(reverse("device-list"), target, format="json", **headers).status_code == 201

    platform_role = Role.objects.create(code="TENANT_VIEW", name="Tenant view", is_system=True)
    platform_role.permissions.add(
        Permission.objects.get(content_type__app_label="devices", codename="view_device")
    )
    OrganizationMembership.objects.create(user=user, tenant=tenant, role=platform_role)
    headers["HTTP_X_ORGANIZATION_ID"] = str(sibling_org.public_id)
    assert client.get(reverse("device-list"), **headers).status_code == 200
    headers.update(
        HTTP_X_TENANT_ID=str(other.public_id), HTTP_X_ORGANIZATION_ID=str(foreign.public_id)
    )
    assert client.get(reverse("device-list"), **headers).status_code == 403
