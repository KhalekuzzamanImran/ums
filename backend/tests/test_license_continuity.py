"""LIC-A04 continuity: validity transitions and per-operation enforcement on real paths.

Licenses are real Ed25519-signed synthetic documents. Only the license evaluation clock is
advanced; ingestion still validates observation timestamps against real time.
"""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from apps.licensing import continuity, entitlements
from apps.licensing.continuity import (
    MATRIX,
    OPERATIONS,
    LicenseContinuityDenied,
    platform_operation_allowed,
    require_platform_operation,
)
from apps.licensing.entitlements import evaluate_license

from .test_edge_protocol_entitlements import (
    _accept,
    _machine,
    _publish,
    _register,
    _submit,
)
from .test_edge_protocol_entitlements import station as station  # noqa: F401
from .test_protocol_extensions import commissioning_station as commissioning_station  # noqa: F401
from .test_worker_tenant_scope import resources as resources  # noqa: F401

pytestmark = [pytest.mark.postgres, pytest.mark.django_db]


def _status(monkeypatch, status):
    monkeypatch.setattr(
        entitlements, "evaluate_license", lambda _tenant: SimpleNamespace(status=status)
    )


def _at(monkeypatch, moment):
    monkeypatch.setattr(entitlements, "timezone", SimpleNamespace(now=lambda: moment))


def test_matrix_is_complete_and_follows_the_approved_policy():
    assert set(MATRIX) == set(entitlements.LICENSE_STATES)
    assert MATRIX["VALID"] == frozenset(OPERATIONS)
    expansion = ("device_allocation", "collector_allocation", "entitlement_expansion")
    for denied in (*expansion, "config_change"):
        assert denied not in MATRIX["GRACE"]
    kept_in_grace = ("collection", "ingestion", "replay", "alerts", "notifications")
    for kept in (*kept_in_grace, "report_generation", "config_maintenance"):
        assert kept in MATRIX["GRACE"]
    assert MATRIX["EXPIRED"] == {"history", "dashboards", "report_download", "license_recovery"}
    for state in ("INVALID", "REVOKED", "UNAVAILABLE"):
        assert MATRIX[state] == {"license_recovery"}
    with pytest.raises(ValueError):
        continuity.status_allows("VALID", "shutdown_equipment")


def test_validity_transitions_drive_collection_and_allocation(station, monkeypatch, settings):
    s = station
    settings.LICENSE_EXPIRY_GRACE_DAYS = 7
    s.vendor.issue({"edge.modbus"})
    collector, token = _register(s)
    meter = _publish(s, collector, s.modbus("MB-1"))
    _accept(s, collector, token, meter)
    expires = evaluate_license(s.tenant).license.expires_at
    assert evaluate_license(s.tenant).status == "VALID"

    # Ordinary grace: established collection and submission continue; no expansion.
    _at(monkeypatch, datetime.fromtimestamp(expires + 86400, tz=UTC))
    assert evaluate_license(s.tenant).status == "GRACE"
    base = f"/api/v1/edge/v2/{collector.public_id}/assignments/{meter.payload['assignment_id']}"
    assert s.client.get(f"{base}/protocol-configuration/", **_machine(token)).status_code == 200
    assert _submit(s, collector, token, meter, 2300).status_code == 200
    with pytest.raises(LicenseContinuityDenied, match="device_allocation"):
        _publish(s, collector, s.modbus("MB-2"))
    with pytest.raises(LicenseContinuityDenied, match="collector_allocation"):
        _register(s, "Second")
    # Explicitly authorized maintenance of existing configuration remains possible.
    endpoint = s_endpoint(meter)
    assert _publish(s, collector, endpoint).payload["endpoint_id"] == str(endpoint.public_id)
    from apps.edge.services import change_credential

    scope = {"actor": s.admin, "tenant_id": s.tenant.public_id, "collector_id": collector.public_id}
    token = change_credential(**scope)

    # After grace: ingestion and collection are refused, nothing is deleted.
    _at(monkeypatch, datetime.fromtimestamp(expires + 8 * 86400, tz=UTC))
    assert evaluate_license(s.tenant).status == "EXPIRED"
    assert s.client.get(f"{base}/protocol-configuration/", **_machine(token)).status_code == 403
    assert _submit(s, collector, token, meter, 2300).status_code == 403
    with pytest.raises(LicenseContinuityDenied, match="config_maintenance"):
        change_credential(**scope)
    # Revocation of a credential stays possible in every state.
    change_credential(**scope, revoke=True)
    from apps.telemetry.models import NumericTelemetry

    assert NumericTelemetry.objects.filter(device__code="MB-1").exists()


def s_endpoint(revision):
    from apps.devices.models import DeviceEndpoint

    return DeviceEndpoint.objects.get(public_id=revision.payload["endpoint_id"])


def test_zero_grace_goes_straight_to_expired(station, monkeypatch, settings):
    s = station
    settings.LICENSE_EXPIRY_GRACE_DAYS = 0
    s.vendor.issue({"edge.modbus"})
    expires = evaluate_license(s.tenant).license.expires_at
    _at(monkeypatch, datetime.fromtimestamp(expires + 1, tz=UTC))
    assert evaluate_license(s.tenant).status == "EXPIRED"


def test_missing_invalid_and_revoked_evidence_fail_closed_without_grace(station, monkeypatch):
    s = station
    from apps.edge.services import protocol_allowed

    assert evaluate_license(s.tenant).status == "UNAVAILABLE"
    with pytest.raises(LicenseContinuityDenied, match="unavailable"):
        protocol_allowed(s.tenant, "MODBUS_TCP")
    with pytest.raises(LicenseContinuityDenied):
        _register(s)
    s.vendor.issue({"edge.modbus"})
    protocol_allowed(s.tenant, "MODBUS_TCP")
    for status in ("INVALID", "REVOKED"):
        _status(monkeypatch, status)
        with pytest.raises(LicenseContinuityDenied):
            protocol_allowed(s.tenant, "MODBUS_TCP", "ingestion")
        assert not platform_operation_allowed(s.tenant, "report_download")
        with pytest.raises(LicenseContinuityDenied):
            require_platform_operation(s.tenant, "report_generation")
        assert continuity.allows(s.tenant, "license_recovery")


def test_reinstated_license_restores_operations(station, monkeypatch):
    s = station
    s.vendor.issue({"edge.modbus"})
    _status(monkeypatch, "REVOKED")
    with pytest.raises(LicenseContinuityDenied):
        _register(s)
    monkeypatch.undo()
    # A signed reinstatement (or a new signed license) returns evaluation to VALID.
    s.vendor.issue({"edge.modbus"})
    assert _register(s, "After reinstatement")[0].is_active


def test_platform_operations_for_expired_licenses(monkeypatch):
    tenant = object()
    _status(monkeypatch, "EXPIRED")
    assert platform_operation_allowed(tenant, "report_download")
    assert not platform_operation_allowed(tenant, "report_generation")
    assert not platform_operation_allowed(tenant, "notifications")
    _status(monkeypatch, "GRACE")
    assert platform_operation_allowed(tenant, "report_generation")
    assert platform_operation_allowed(tenant, "notifications")
    # Owner directive 2026-12-14: no exception for tenants that never installed a license.
    _status(monkeypatch, "UNAVAILABLE")
    for operation in ("report_generation", "report_download", "notifications"):
        assert not platform_operation_allowed(tenant, operation)
    assert continuity.allows(tenant, "license_recovery")


def test_unreachable_vendor_does_not_invalidate_a_valid_local_license(station, settings):
    s = station
    settings.LICENSE_VENDOR_QUEUE_ENDPOINT = "https://127.0.0.1:9/queue/"
    settings.LICENSE_VENDOR_ENDPOINT = "https://127.0.0.1:9/"
    s.vendor.issue({"edge.modbus"})
    assert evaluate_license(s.tenant).status == "VALID"
    assert continuity.allows(s.tenant, "ingestion")


def test_expired_license_keeps_features_for_reads_only(station, monkeypatch, settings):
    from apps.capabilities.effective import effective_capabilities

    s = station
    settings.LICENSE_EXPIRY_GRACE_DAYS = 7
    s.vendor.issue({"edge.modbus"})
    expires = evaluate_license(s.tenant).license.expires_at
    _at(monkeypatch, datetime.fromtimestamp(expires + 86400, tz=UTC))
    assert "edge.modbus" in effective_capabilities(s.tenant).features
    _at(monkeypatch, datetime.fromtimestamp(expires + 8 * 86400, tz=UTC))
    assert effective_capabilities(s.tenant).features == {}
    assert "edge.modbus" in effective_capabilities(s.tenant, read_only=True).features
