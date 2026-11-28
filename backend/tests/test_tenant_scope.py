from types import SimpleNamespace
from uuid import uuid4

import pytest
from api.organization_scope import resolve_tenant
from apps.tenancy.services import parse_mapping
from config.admin import PlatformAdminSite
from django.core.exceptions import ValidationError
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError as APIValidationError


def test_staff_cannot_enter_platform_admin():
    request = SimpleNamespace(
        user=SimpleNamespace(is_active=True, is_staff=True, is_superuser=False)
    )
    assert not PlatformAdminSite().has_permission(request)


@pytest.mark.parametrize("header", [None, "malformed"])
def test_tenant_header_is_required_and_validated_before_querying(header):
    request = SimpleNamespace(
        user=SimpleNamespace(is_authenticated=True, is_active=True),
        headers={"X-Tenant-ID": header},
    )
    with pytest.raises(APIValidationError):
        resolve_tenant(request)


def test_inactive_identity_cannot_resolve_tenant():
    request = SimpleNamespace(user=SimpleNamespace(is_authenticated=True, is_active=False))
    with pytest.raises(PermissionDenied):
        resolve_tenant(request)


def test_mapping_rejects_duplicate_canonical_organization_ids():
    organization_id, tenant_id = uuid4(), uuid4()
    rows = [
        {"organization_id": str(organization_id), "tenant_id": str(tenant_id)},
        {"organization_id": organization_id.hex, "tenant_id": str(tenant_id)},
    ]
    with pytest.raises(ValidationError, match="Duplicate"):
        parse_mapping(rows)
