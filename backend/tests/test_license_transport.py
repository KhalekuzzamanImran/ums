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
