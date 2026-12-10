import json
import ssl
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlsplit

from apps.licensing.exchange import MAX_RESPONSE_BYTES, accept_response, export_request
from apps.licensing.trust_store import import_trust
from django.conf import settings


class VendorUnavailable(OSError):
    """The configured service could not provide a successful response."""


def _exchange(document):
    raw_endpoint = settings.LICENSE_VENDOR_ENDPOINT
    endpoint = urlsplit(raw_endpoint)
    if (
        endpoint.scheme != "https"
        or not endpoint.hostname
        or endpoint.username is not None
        or endpoint.query
        or endpoint.fragment
        or any(character.isspace() for character in raw_endpoint)
    ):
        raise ValueError("Configure a trusted HTTPS license vendor endpoint.")
    connection = HTTPSConnection(
        endpoint.hostname, endpoint.port, timeout=5, context=ssl.create_default_context()
    )
    try:
        connection.connect()
        connection.sock.settimeout(10)
        connection.request(
            "POST",
            endpoint.path or "/",
            body=json.dumps(document).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        with connection.getresponse() as response:
            if response.status != 200:
                raise VendorUnavailable(
                    "Vendor license exchange did not return a successful response."
                )
            if response.headers.get_content_type() != "application/json":
                raise ValueError("Unexpected vendor license response content type.")
            return response.read(MAX_RESPONSE_BYTES + 1)
    except VendorUnavailable:
        raise
    except (OSError, HTTPException) as exc:
        raise VendorUnavailable("Could not complete the vendor license exchange.") from exc
    finally:
        connection.close()


class LegacyExchangeDisabled(PermissionError):
    """The deprecated unauthenticated exchange is not enabled for this installation."""


def synchronize_license(*, tenant_id, actor):
    """Deprecated bare exchange. Use the authenticated queue (`submit_online_activation`)."""
    if not settings.LICENSE_LEGACY_EXCHANGE_ENABLED:
        raise LegacyExchangeDisabled(
            "The unauthenticated license exchange is deprecated and disabled; use "
            "license_exchange --submit and --poll with the vendor activation queue."
        )
    request = export_request(tenant_id=tenant_id, actor=actor)
    response = _exchange(request)
    return accept_response(response, tenant_id=tenant_id, actor=actor)


# Vendor online activation queue -------------------------------------------------
# The installation submits its own activation or renewal request with its installation
# credential; a vendor operator reviews it, and the installation polls for the signed
# response. The installation never chooses a plan or term.

QUEUE_STATUSES = {"PENDING", "ISSUED", "REJECTED"}
MAX_QUEUE_BYTES = MAX_RESPONSE_BYTES + 4096


def _queue_endpoint():
    raw = settings.LICENSE_VENDOR_QUEUE_ENDPOINT
    endpoint = urlsplit(raw)
    if (
        endpoint.scheme != "https"
        or not endpoint.hostname
        or endpoint.username is not None
        or endpoint.password is not None
        or endpoint.query
        or endpoint.fragment
        or not endpoint.path.endswith("/")
        or any(character.isspace() for character in raw)
    ):
        raise ValueError("Configure a trusted HTTPS vendor activation queue endpoint.")
    return endpoint


def _installation_token():
    path = settings.LICENSE_VENDOR_CREDENTIAL_FILE
    if not path:
        raise ValueError("Configure the installation credential file.")
    with open(path, encoding="utf-8") as stream:
        token = stream.read(257).strip()
    if not 32 <= len(token) <= 128 or any(character.isspace() for character in token):
        raise ValueError("The installation credential file is invalid.")
    return token


def synchronize_trust(*, tenant_id, actor):
    if not (actor.is_active and actor.is_superuser):
        raise PermissionError("Platform administrator required.")
    return import_trust(_queue_request("GET", "trust/"), actor=actor, tenant_id=tenant_id)


def _queue_request(method, path, body=None):
    endpoint = _queue_endpoint()
    token = _installation_token()
    context = ssl.create_default_context(cafile=settings.LICENSE_VENDOR_CA_FILE or None)
    connection = HTTPSConnection(endpoint.hostname, endpoint.port, timeout=5, context=context)
    headers = {"Accept": "application/json", "Authorization": f"Installation {token}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    try:
        connection.connect()
        connection.sock.settimeout(10)
        connection.request(method, endpoint.path + path, body=body, headers=headers)
        with connection.getresponse() as response:
            content = response.read(MAX_QUEUE_BYTES + 1)
            if response.status not in (200, 202):
                raise VendorUnavailable(
                    f"The vendor activation queue answered HTTP {response.status}."
                )
            if response.headers.get_content_type() != "application/json":
                raise ValueError("Unexpected vendor activation queue content type.")
    except VendorUnavailable:
        raise
    except (OSError, HTTPException) as exc:
        # Includes ssl.SSLCertVerificationError, which is also a ValueError.
        raise VendorUnavailable("Could not reach the vendor activation queue.") from exc
    finally:
        connection.close()
    if len(content) > MAX_QUEUE_BYTES:
        raise ValueError("The vendor activation queue response is too large.")
    return content


def _queue_call(method, path, body=None):
    content = _queue_request(method, path, body)
    try:
        document = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid vendor activation queue JSON.") from exc
    if not isinstance(document, dict) or document.get("status") not in QUEUE_STATUSES:
        raise ValueError("Vendor activation queue contract mismatch.")
    return document


def submit_online_activation(*, tenant_id, actor, request_id):
    """Queue this installation's activation or renewal request; retries reuse ``request_id``."""
    request = export_request(tenant_id=tenant_id, actor=actor)
    body = json.dumps(
        {"activation_request": json.dumps(request), "request_id": str(request_id)}
    ).encode("utf-8")
    document = _queue_call("POST", "", body)
    if document.get("request_id") != str(request_id):
        raise ValueError("Vendor activation queue contract mismatch.")
    return {"request_id": str(request_id), "status": document["status"]}


def poll_online_activation(*, tenant_id, actor, request_id):
    """Fetch a queued request's state; an issued response is verified and imported."""
    export_request(tenant_id=tenant_id, actor=actor)  # platform administrator and tenant check
    document = _queue_call("GET", f"{request_id}/")
    if document.get("request_id") != str(request_id):
        raise ValueError("Vendor activation queue contract mismatch.")
    result = {"request_id": str(request_id), "status": document["status"]}
    if document["status"] == "REJECTED":
        result["reason"] = str(document.get("reason", ""))[:200]
    if document["status"] == "ISSUED":
        raw = json.dumps(document.get("response"), separators=(",", ":")).encode("utf-8")
        saved = accept_response(raw, tenant_id=tenant_id, actor=actor)
        result.update(license_id=str(saved.vendor_license_id), sequence=saved.sequence)
    return result
