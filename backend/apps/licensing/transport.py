import json
import ssl
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlsplit

from apps.licensing.exchange import MAX_RESPONSE_BYTES, accept_response, export_request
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


def synchronize_license(*, tenant_id, actor):
    request = export_request(tenant_id=tenant_id, actor=actor)
    response = _exchange(request)
    return accept_response(response, tenant_id=tenant_id, actor=actor)
