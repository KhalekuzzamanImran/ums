"""Tenant-administrator visibility of license state and protocol entitlements."""

import pytest
from apps.organizations.models import OrganizationMembership

from .test_edge_protocol_entitlements import station as station  # noqa: F401
from .test_protocol_extensions import commissioning_station as commissioning_station  # noqa: F401
from .test_tenant_admin import _call, _member, _role
from .test_tenant_admin import org_admin as org_admin  # noqa: F401
from .test_worker_tenant_scope import resources as resources  # noqa: F401

pytestmark = [pytest.mark.postgres, pytest.mark.django_db]


def test_entitlements_report_license_and_effect_per_protocol(org_admin, station, settings):
    assert org_admin["tenant"] == station.tenant
    assert _call(org_admin, "get", "entitlements/").status_code == 404  # default-off
    settings.TENANT_ENTITLEMENTS_API_ENABLED = True

    unlicensed = _call(org_admin, "get", "entitlements/").json()
    assert unlicensed["license_state"] == "UNAVAILABLE"
    assert unlicensed["permitted_operations"] == ["license_recovery"]
    assert not any(row["active"] or row["licensed"] for row in unlicensed["protocols"])

    station.vendor.issue({"edge.modbus", "edge.snmp.events"})
    body = _call(org_admin, "get", "entitlements/").json()
    rows = {row["protocol"]: row for row in body["protocols"]}
    assert body["license_state"] == "VALID" and body["expires_at"] and body["grace_days"] >= 0
    assert "ingestion" in body["permitted_operations"]
    for protocol in ("MODBUS_TCP", "MODBUS_RTU", "MODBUS_RTU_TCP", "SNMP_TRAP"):
        assert rows[protocol] | {"protocol": None} == {
            "protocol": None,
            "feature": rows[protocol]["feature"],
            "licensed": True,
            "selected": True,
            "active": True,
        }
    for protocol in ("BACNET_IP", "SNMP", "MQTT"):
        assert (rows[protocol]["licensed"], rows[protocol]["active"]) == (False, False)
    fields = {"license_state", "expires_at", "grace_days", "permitted_operations", "protocols"}
    assert set(body) == fields


def test_entitlements_need_organization_wide_settings_access(org_admin, settings):
    settings.TENANT_ENTITLEMENTS_API_ENABLED = True
    reader = _member(org_admin["tenant"], "reader-only@example.test")
    role = _role(org_admin["org"], "VIEW", "view_device")
    OrganizationMembership.objects.create(user=reader, organization=org_admin["org"], role=role)
    from rest_framework.test import APIClient

    client = APIClient()
    client.force_authenticate(reader)
    assert _call(org_admin, "get", "entitlements/", client=client).status_code == 403
    # Another tenant's organization cannot be addressed with this tenant's membership.
    other = dict(org_admin["headers"], HTTP_X_TENANT_ID=str(org_admin["other"].public_id))
    response = org_admin["client"].get("/api/v1/admin/entitlements/", **other)
    assert response.status_code in (403, 404)
