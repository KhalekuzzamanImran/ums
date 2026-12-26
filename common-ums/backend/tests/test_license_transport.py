import json
import ssl
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from apps.licensing import transport
from apps.licensing.exchange import MAX_RESPONSE_BYTES, activation_request


def test_legacy_sync_is_refused_unless_explicitly_enabled(settings, monkeypatch):
    settings.LICENSE_VENDOR_ENDPOINT = "https://licenses.example.test/exchange/v1"
    settings.LICENSE_LEGACY_EXCHANGE_ENABLED = False
    export, connection_class = MagicMock(), MagicMock()
    monkeypatch.setattr(transport, "export_request", export)
    monkeypatch.setattr(transport, "HTTPSConnection", connection_class)
    with pytest.raises(transport.LegacyExchangeDisabled, match="deprecated"):
        transport.synchronize_license(tenant_id=uuid4(), actor=object())
    export.assert_not_called()
    connection_class.assert_not_called()


def test_vendor_sync_uses_configured_verified_https_and_signed_import(settings, monkeypatch):
    settings.LICENSE_VENDOR_ENDPOINT = "https://licenses.example.test/exchange/v1"
    settings.LICENSE_LEGACY_EXCHANGE_ENABLED = True
    document = activation_request(uuid4(), uuid4(), 4)
    export = MagicMock(return_value=document)
    accept = MagicMock()
    connection_class = MagicMock()
    connection = connection_class.return_value
    response = connection.getresponse.return_value.__enter__.return_value
    response.status = 200
    response.headers.get_content_type.return_value = "application/json"
    response.read.return_value = b'{"version":1}'
    monkeypatch.setattr(transport, "export_request", export)
    monkeypatch.setattr(transport, "accept_response", accept)
    monkeypatch.setattr(transport, "HTTPSConnection", connection_class)
    actor = object()
    tenant_id = uuid4()
    assert transport.synchronize_license(tenant_id=tenant_id, actor=actor) is accept.return_value
    export.assert_called_once_with(tenant_id=tenant_id, actor=actor)
    assert connection_class.call_args.args == ("licenses.example.test", None)
    context = connection_class.call_args.kwargs["context"]
    assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
    assert connection_class.call_args.kwargs["timeout"] == 5
    connection.sock.settimeout.assert_called_once_with(10)
    assert connection.request.call_args.args == ("POST", "/exchange/v1")
    response.read.assert_called_once_with(MAX_RESPONSE_BYTES + 1)
    accept.assert_called_once_with(b'{"version":1}', tenant_id=tenant_id, actor=actor)
    connection.close.assert_called_once()

    accept.reset_mock()
    response.status = 307
    with pytest.raises(transport.VendorUnavailable):
        transport.synchronize_license(tenant_id=tenant_id, actor=actor)
    accept.assert_not_called()

    settings.LICENSE_VENDOR_ENDPOINT = "http://licenses.example.test/exchange/v1"
    with pytest.raises(ValueError, match="HTTPS"):
        transport.synchronize_license(tenant_id=tenant_id, actor=actor)
    assert connection_class.call_count == 2


def _queue(settings, monkeypatch, tmp_path, status, document, *, stub_export=True):
    token = tmp_path / "installation.token"
    token.write_text("t" * 43 + "\n", encoding="utf-8")
    settings.LICENSE_VENDOR_QUEUE_ENDPOINT = "https://vendor.example.test:8443/api/queue/"
    settings.LICENSE_VENDOR_CREDENTIAL_FILE = str(token)
    settings.LICENSE_VENDOR_CA_FILE = ""
    connection_class = MagicMock()
    response = connection_class.return_value.getresponse.return_value.__enter__.return_value
    response.status = status
    response.headers.get_content_type.return_value = "application/json"
    response.read.return_value = json.dumps(document).encode()
    monkeypatch.setattr(transport, "HTTPSConnection", connection_class)
    if stub_export:
        monkeypatch.setattr(
            transport,
            "export_request",
            MagicMock(return_value=activation_request(uuid4(), uuid4(), None)),
        )
    return connection_class


def test_online_queue_submits_with_the_installation_credential(settings, monkeypatch, tmp_path):
    request_id = uuid4()
    connection_class = _queue(
        settings, monkeypatch, tmp_path, 202, {"request_id": str(request_id), "status": "PENDING"}
    )
    result = transport.submit_online_activation(
        tenant_id=uuid4(), actor=object(), request_id=request_id
    )
    assert result == {"request_id": str(request_id), "status": "PENDING"}
    assert connection_class.call_args.args == ("vendor.example.test", 8443)
    context = connection_class.call_args.kwargs["context"]
    assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
    method, path = connection_class.return_value.request.call_args.args
    kwargs = connection_class.return_value.request.call_args.kwargs
    assert (method, path) == ("POST", "/api/queue/")
    assert kwargs["headers"]["Authorization"] == "Installation " + "t" * 43
    body = json.loads(kwargs["body"])
    assert json.loads(body["activation_request"])["operation"] == "activate"
    assert body["request_id"] == str(request_id)


def test_online_queue_imports_only_issued_responses(settings, monkeypatch, tmp_path):
    request_id = uuid4()
    accept = MagicMock()
    accept.return_value.vendor_license_id, accept.return_value.sequence = uuid4(), 1
    monkeypatch.setattr(transport, "accept_response", accept)
    envelope = {"version": 1, "payload": "cA==", "signature": "cw=="}
    issued = {"request_id": str(request_id), "status": "ISSUED", "response": envelope}
    connection_class = _queue(settings, monkeypatch, tmp_path, 200, issued)
    result = transport.poll_online_activation(
        tenant_id=uuid4(), actor=object(), request_id=request_id
    )
    assert result["status"] == "ISSUED" and result["sequence"] == 1
    assert json.loads(accept.call_args.args[0]) == envelope
    method, path = connection_class.return_value.request.call_args.args
    assert (method, path) == ("GET", f"/api/queue/{request_id}/")

    accept.reset_mock()
    rejected = {"request_id": str(request_id), "status": "REJECTED", "reason": "No contract"}
    response = connection_class.return_value.getresponse.return_value.__enter__.return_value
    response.read.return_value = json.dumps(rejected).encode()
    assert transport.poll_online_activation(
        tenant_id=uuid4(), actor=object(), request_id=request_id
    ) == {"request_id": str(request_id), "status": "REJECTED", "reason": "No contract"}
    accept.assert_not_called()
    for document in ({"request_id": str(uuid4()), "status": "ISSUED"}, {"status": "DONE"}):
        response.read.return_value = json.dumps(document).encode()
        with pytest.raises(ValueError, match="contract"):
            transport.poll_online_activation(
                tenant_id=uuid4(), actor=object(), request_id=request_id
            )
    accept.assert_not_called()
    response.status = 401
    with pytest.raises(transport.VendorUnavailable, match="401"):
        transport.poll_online_activation(tenant_id=uuid4(), actor=object(), request_id=request_id)


def test_online_queue_requires_https_and_a_credential(settings, monkeypatch, tmp_path):
    connection_class = _queue(settings, monkeypatch, tmp_path, 202, {})
    settings.LICENSE_VENDOR_QUEUE_ENDPOINT = "http://vendor.example.test/api/queue/"
    with pytest.raises(ValueError, match="HTTPS"):
        transport.submit_online_activation(tenant_id=uuid4(), actor=object(), request_id=uuid4())
    settings.LICENSE_VENDOR_QUEUE_ENDPOINT = "https://vendor.example.test/api/queue/"
    (tmp_path / "installation.token").write_text("short", encoding="utf-8")
    with pytest.raises(ValueError, match="credential"):
        transport.submit_online_activation(tenant_id=uuid4(), actor=object(), request_id=uuid4())
    settings.LICENSE_VENDOR_CREDENTIAL_FILE = ""
    with pytest.raises(ValueError, match="credential"):
        transport.submit_online_activation(tenant_id=uuid4(), actor=object(), request_id=uuid4())
    connection_class.assert_not_called()


def test_online_queue_unavailability_leaves_the_license_unchanged(settings, monkeypatch, tmp_path):
    accept = MagicMock()
    monkeypatch.setattr(transport, "accept_response", accept)
    connection_class = _queue(
        settings, monkeypatch, tmp_path, 503, {"error": "Signing unavailable"}
    )
    with pytest.raises(transport.VendorUnavailable, match="503"):
        transport.poll_online_activation(tenant_id=uuid4(), actor=object(), request_id=uuid4())
    connection_class.return_value.connect.side_effect = ConnectionRefusedError()
    with pytest.raises(transport.VendorUnavailable, match="reach"):
        transport.poll_online_activation(tenant_id=uuid4(), actor=object(), request_id=uuid4())
    accept.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize("defect", ["tampered", "installation", "untrusted-key"])
def test_issued_responses_are_verified_before_import(defect, settings, monkeypatch, tmp_path):
    """Signature, installation and trust are checked by the real import on every poll."""
    import base64

    from apps.licensing.models import Installation, InstalledLicense
    from apps.tenancy.models import Tenant
    from apps.users.models import User
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from django.utils import timezone

    tenant = Tenant.objects.create(code="queue", name="Queue")
    installation, _ = Installation.objects.get_or_create(singleton=1)
    actor = User.objects.create_superuser(email="queue-platform@example.test")
    vendor, stranger = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    settings.LICENSE_VERIFICATION_KEYS = json.dumps(
        {"vendor": base64.b64encode(vendor.public_key().public_bytes_raw()).decode()}
    )
    now = int(timezone.now().timestamp())
    document = {
        "version": 1,
        "algorithm": "Ed25519",
        "key_id": "vendor",
        "license_id": str(uuid4()),
        "installation_id": str(uuid4() if defect == "installation" else installation.public_id),
        "tenant_id": str(tenant.public_id),
        "sequence": 1,
        "issued_at": now - 5,
        "not_before": now - 5,
        "expires_at": now + 3600,
        "modules": ["bms"],
        "features": ["bms.edge"],
        "device_capacity": 1,
        "collector_capacity": 1,
    }
    payload = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    signature = (stranger if defect == "untrusted-key" else vendor).sign(payload)
    if defect == "tampered":
        payload = payload.replace(b'"device_capacity":1', b'"device_capacity":9')
    envelope = {
        "version": 1,
        "payload": base64.b64encode(payload).decode(),
        "signature": base64.b64encode(signature).decode(),
    }
    request_id = uuid4()
    issued = {"request_id": str(request_id), "status": "ISSUED", "response": envelope}
    _queue(settings, monkeypatch, tmp_path, 200, issued, stub_export=False)
    with pytest.raises(ValueError):
        transport.poll_online_activation(
            tenant_id=tenant.public_id, actor=actor, request_id=request_id
        )
    assert not InstalledLicense.objects.filter(tenant=tenant).exists()
