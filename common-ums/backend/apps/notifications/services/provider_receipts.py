import hashlib
import hmac
from datetime import UTC, datetime, timedelta

from apps.audit.services.writer import AuditWriter
from apps.notifications.models import (
    NotificationDelivery,
    NotificationProviderReceipt,
    ProviderDeliveryState,
)
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

MAX_CLOCK_SKEW = timedelta(minutes=5)
FINAL_STATES = {ProviderDeliveryState.DELIVERED, ProviderDeliveryState.FAILED}
ORDER = {
    ProviderDeliveryState.QUEUED: 0,
    ProviderDeliveryState.SUBMITTED: 1,
    ProviderDeliveryState.ACCEPTED: 2,
    ProviderDeliveryState.DELIVERED: 3,
    ProviderDeliveryState.FAILED: 3,
    ProviderDeliveryState.UNKNOWN: 4,
}


def verify_signature(channel, timestamp, signature, body, *, now=None):
    now = now or timezone.now()
    try:
        epoch = int(timestamp)
    except (TypeError, ValueError) as exc:
        raise PermissionDenied("Invalid receipt authentication.") from exc
    signed_at = datetime.fromtimestamp(epoch, tz=UTC)
    if abs(now - signed_at) > MAX_CLOCK_SKEW:
        raise PermissionDenied("Invalid receipt authentication.")
    credential = channel.credential
    if (
        credential is None
        or not credential.is_active
        or credential.organization_id != channel.organization_id
        or credential.credential_type != "TOKEN"
    ):
        raise PermissionDenied("Receipt authentication is not configured.")
    try:
        key = credential.resolve_secret().get("receipt_hmac_key")
    except (ValidationError, AttributeError) as exc:
        raise PermissionDenied("Receipt authentication is not configured.") from exc
    if not isinstance(key, str) or len(key.encode()) < 32:
        raise PermissionDenied("Receipt authentication is not configured.")
    expected = hmac.new(key.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature.lower()):
        raise PermissionDenied("Invalid receipt authentication.")


def _state(value):
    allowed = {
        ProviderDeliveryState.SUBMITTED,
        ProviderDeliveryState.ACCEPTED,
        ProviderDeliveryState.DELIVERED,
        ProviderDeliveryState.FAILED,
        ProviderDeliveryState.UNKNOWN,
    }
    if value not in allowed:
        raise ValueError("Unsupported provider receipt state.")
    return value


@transaction.atomic
def accept_receipt(channel, payload, body, *, now=None):
    now = now or timezone.now()
    try:
        receipt_id = payload["receipt_id"]
        reference = payload["provider_reference"]
        state = _state(payload["state"])
        raw_occurred = payload["occurred_at"]
        occurred_at = (
            raw_occurred
            if isinstance(raw_occurred, datetime)
            else datetime.fromisoformat(raw_occurred.replace("Z", "+00:00"))
        )
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ValueError("Invalid provider receipt payload.") from exc
    if (
        not isinstance(receipt_id, str)
        or not 1 <= len(receipt_id) <= 160
        or not isinstance(reference, str)
        or not 1 <= len(reference) <= 160
        or occurred_at.tzinfo is None
        or occurred_at > now + MAX_CLOCK_SKEW
    ):
        raise ValueError("Invalid provider receipt payload.")
    digest = hashlib.sha256(body).hexdigest()
    existing = NotificationProviderReceipt.objects.filter(
        channel=channel, receipt_id=receipt_id
    ).first()
    if existing:
        if not hmac.compare_digest(existing.payload_digest, digest):
            raise ValueError("Receipt identifier was already used with different content.")
        return existing, False
    delivery = (
        NotificationDelivery.objects.select_for_update(of=("self",))
        .filter(channel=channel, provider_reference=reference)
        .first()
    )
    if delivery is None:
        raise ValueError("Delivery reference was not found.")
    current = delivery.provider_state
    applied = occurred_at >= (delivery.provider_state_at or delivery.created_at)
    outcome = "APPLIED"
    if not applied:
        outcome = "STALE"
    elif current in FINAL_STATES and state in FINAL_STATES and current != state:
        delivery.provider_state = ProviderDeliveryState.UNKNOWN
        delivery.provider_state_at = occurred_at
        delivery.save(update_fields=["provider_state", "provider_state_at", "updated_at"])
        state = ProviderDeliveryState.UNKNOWN
        outcome = "CONFLICT"
    elif ORDER[state] >= ORDER[current] or state == ProviderDeliveryState.UNKNOWN:
        delivery.provider_state = state
        delivery.provider_state_at = occurred_at
        delivery.save(update_fields=["provider_state", "provider_state_at", "updated_at"])
    else:
        applied = False
        outcome = "REGRESSION"
    try:
        with transaction.atomic():
            receipt = NotificationProviderReceipt.objects.create(
                channel=channel,
                delivery=delivery,
                receipt_id=receipt_id,
                payload_digest=digest,
                provider_state=state,
                occurred_at=occurred_at,
                received_at=now,
                applied=applied,
                outcome=outcome,
            )
    except IntegrityError:
        # A concurrent duplicate is resolved by the unique receipt identity.
        receipt = NotificationProviderReceipt.objects.get(channel=channel, receipt_id=receipt_id)
        if not hmac.compare_digest(receipt.payload_digest, digest):
            raise ValueError(
                "Receipt identifier was already used with different content."
            ) from None
        return receipt, False
    AuditWriter.write(
        organization=channel.organization,
        category="NOTIFICATION",
        action="RECEIPT",
        actor_type="MACHINE",
        actor_identifier=f"notification-provider:{channel.public_id}",
        object_type="NotificationDelivery",
        object_id=str(delivery.public_id),
        object_repr=state,
        message="Authenticated provider delivery receipt processed.",
        metadata={"receipt_id": receipt_id, "outcome": outcome},
    )
    return receipt, True
