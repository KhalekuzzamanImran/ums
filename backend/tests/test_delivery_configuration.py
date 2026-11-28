import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from apps.devices.inventory import parse_inventory
from apps.licensing.verification import verify_license
from apps.reports.services.access import validate_parameters
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.apps import apps
from django.core.exceptions import ValidationError


def test_bacnet_models_are_registered_for_django_flush():
    for name in ("BacnetController", "BacnetPoint"):
        model = apps.get_model("devices", name)
        assert model._meta.db_table == f"devices_{name.lower()}"
        assert model._meta.managed


def test_inventory_rejects_duplicates_and_non_integer_identifiers():
    row = {"object_type": 0, "object_instance": 5, "property_identifier": 85, "name": "Temperature"}
    assert parse_inventory([row]) == {(0, 5, 85): "Temperature"}
    with pytest.raises(ValidationError, match="Duplicate"):
        parse_inventory([row, row])
    with pytest.raises(ValidationError, match="integers"):
        parse_inventory([{**row, "object_type": False}])


def test_report_parameters_reject_unknown_keys_and_naive_timestamps():
    field = SimpleNamespace(
        key="start", default_value=None, is_required=True, data_type="DATETIME", validation={}
    )
    definition = SimpleNamespace(
        default_parameters={}, parameters=SimpleNamespace(all=lambda: [field])
    )
    with pytest.raises(ValueError, match="Unknown"):
        validate_parameters(definition, {"device_id": "arbitrary"})
    with pytest.raises(ValueError, match="Invalid"):
        validate_parameters(definition, {"start": "2026-11-28T00:00:00"})
    params = {"start": "2026-11-28T00:00:00Z"}
    assert validate_parameters(definition, params) == params


def test_ed25519_license_checks_signature_and_installation():
    installation, tenant = uuid4(), uuid4()
    key = Ed25519PrivateKey.generate()
    data = {
        "version": 1,
        "algorithm": "Ed25519",
        "key_id": "test",
        "license_id": str(uuid4()),
        "installation_id": str(installation),
        "tenant_id": str(tenant),
        "sequence": 1,
        "issued_at": 1,
        "not_before": 2,
        "expires_at": 3,
        "modules": ["monitoring"],
        "features": ["monitoring.read"],
        "device_capacity": 20,
        "collector_capacity": 2,
    }
    payload = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    signature = key.sign(payload)
    trusted = {"test": key.public_key()}
    license_data = verify_license(
        payload, signature, trusted_keys=trusted, installation_id=installation
    )
    assert license_data.tenant_id == tenant
    assert license_data.device_capacity == 20
    with pytest.raises(ValueError, match="signature"):
        verify_license(
            payload + b" ", signature, trusted_keys=trusted, installation_id=installation
        )
    with pytest.raises(ValueError, match="canonical"):
        spaced = payload + b" "
        verify_license(spaced, key.sign(spaced), trusted_keys=trusted, installation_id=installation)
    with pytest.raises(ValueError, match="another installation"):
        verify_license(payload, signature, trusted_keys=trusted, installation_id=uuid4())
    with pytest.raises(ValueError, match="Untrusted"):
        verify_license(payload, signature, trusted_keys={}, installation_id=installation)
