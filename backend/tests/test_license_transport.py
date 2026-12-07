import json
import ssl
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from apps.licensing import transport
from apps.licensing.exchange import MAX_RESPONSE_BYTES, activation_request


def test_vendor_sync_uses_configured_verified_https_and_signed_import(settings, monkeypatch):
    settings.LICENSE_VENDOR_ENDPOINT = "https://licenses.example.test/exchange/v1"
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


def _queue(settings, monkeypatch, tmp_path, status, document):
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
