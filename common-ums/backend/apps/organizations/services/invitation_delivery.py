"""Invitation delivery channels. Nothing here sends a password, and nothing sends to an
external service.

``TENANT_INVITATION_DELIVERY``:

* ``none`` (default): no approved provider is configured, so invitations are refused
  (fail closed) rather than created undeliverable.
* ``manual``: the explicitly authorized offline workflow. The single-use activation link
  is returned once, in the creating administrator's response, for hand-over through a
  secure channel; it is never stored or shown again.
* ``synthetic``: records messages in the in-process ``OUTBOX`` for isolated tests and
  qualification. Refused unless ``TENANT_INVITATION_SYNTHETIC_ALLOWED`` is set, which
  only test and qualification settings do.

A production e-mail or SMS provider is a separate, approved integration and is not
implemented here.
"""

from urllib.parse import quote, urlsplit

from django.conf import settings
from django.db import transaction

OUTBOX = []


class DeliveryUnavailable(Exception):
    """No approved delivery channel is configured for invitations."""


def activation_link(token):
    target = settings.TENANT_INVITATION_ACCEPT_URL
    url = urlsplit(target)
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.fragment:
        raise DeliveryUnavailable("Configure a trusted HTTPS invitation activation page.")
    # The secret travels in the fragment, which browsers never send to servers or proxies.
    return f"{target}#token={quote(token, safe='')}"


def deliver(invitation, token):
    channel = settings.TENANT_INVITATION_DELIVERY
    if channel == "manual":
        return {"activation_link": activation_link(token)}
    if channel == "synthetic" and settings.TENANT_INVITATION_SYNTHETIC_ALLOWED:
        message = {
            "to": invitation.email,
            "organization": invitation.organization.name,
            "link": activation_link(token),
            "expires_at": invitation.expires_at.isoformat(),
        }
        transaction.on_commit(lambda: OUTBOX.append(message))
        return {}
    raise DeliveryUnavailable("No approved invitation delivery is configured.")
