import hashlib
import hmac
from datetime import UTC, datetime, timedelta

import pytest
from apps.alerts.models import AlertInstance, AlertRule
from apps.credentials.models import CredentialProfile
from apps.notifications.models import (
    NotificationChannel,
    NotificationDelivery,
    NotificationProviderReceipt,
    ProviderDeliveryState,
)
from apps.notifications.services.provider_receipts import accept_receipt, verify_signature
from django.core.exceptions import PermissionDenied

from .test_worker_tenant_scope import resources as resources


@pytest.mark.postgres
@pytest.mark.django_db
def test_provider_receipts_authenticate_are_idempotent_and_reject_stale_or_conflicting(
    resources, monkeypatch
):
    (tenant, _), (endpoint, _) = resources
    org = endpoint.device.organization
    key = "fake-provider-receipt-key-that-is-at-least-32-bytes"
    credential = CredentialProfile.objects.create(
        organization=org,
        name="Fake provider receipt key",
        credential_type="TOKEN",
        key_id="test",
        encrypted_secret=b"test-only-encrypted-placeholder",
    )
    monkeypatch.setattr(CredentialProfile, "resolve_secret", lambda self: {"receipt_hmac_key": key})
    channel = NotificationChannel.objects.create(
        organization=org,
        code="FAKE_PROVIDER",
        name="Fake provider",
        channel_type="SMS",
        credential=credential,
    )
    now = datetime(2026, 1, 1, tzinfo=UTC)
    rule = AlertRule.objects.create(organization=org, code="RECEIPT", name="Receipt test")
    alert = AlertInstance.objects.create(
        organization=org,
        rule=rule,
        dedup_key="provider-receipt-test",
        title="Receipt test",
        first_triggered_at=now,
        last_triggered_at=now,
    )
    delivery = NotificationDelivery.objects.create(
        alert=alert,
        channel=channel,
        event_type="TRIGGERED",
        idempotency_key="provider-receipt-test-delivery",
        status="SENT",
        provider_reference="fake-reference",
        provider_state=ProviderDeliveryState.ACCEPTED,
        provider_state_at=now,
        scheduled_for=now,
    )
    payload = {
        "receipt_id": "receipt-1",
        "provider_reference": "fake-reference",
        "state": "DELIVERED",
        "occurred_at": (now + timedelta(seconds=1)).isoformat(),
    }
    body = (
        b'{"receipt_id":"receipt-1","provider_reference":"fake-reference",'
        b'"state":"DELIVERED","occurred_at":"2026-01-01T00:00:01+00:00"}'
    )
    timestamp = str(int(now.timestamp()))
    signature = hmac.new(key.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    verify_signature(channel, timestamp, signature, body, now=now)
    with pytest.raises(PermissionDenied):
        verify_signature(channel, timestamp, "0" * 64, body, now=now)

    receipt, created = accept_receipt(channel, payload, body, now=now + timedelta(seconds=2))
    assert created and receipt.applied
    assert NotificationDelivery.objects.get(pk=delivery.pk).provider_state == "DELIVERED"
    duplicate, created = accept_receipt(channel, payload, body, now=now + timedelta(seconds=3))
    assert not created and duplicate.pk == receipt.pk
    changed_payload = {**payload, "state": "FAILED"}
    with pytest.raises(ValueError, match="different content"):
        accept_receipt(channel, changed_payload, body + b" ", now=now + timedelta(seconds=4))

    stale_payload = {
        "receipt_id": "receipt-stale",
        "provider_reference": "fake-reference",
        "state": "ACCEPTED",
        "occurred_at": (now - timedelta(seconds=1)).isoformat(),
    }
    stale, created = accept_receipt(
        channel,
        stale_payload,
        b"stale receipt body",
        now=now + timedelta(seconds=5),
    )
    assert created and not stale.applied and stale.outcome == "STALE"
    assert NotificationProviderReceipt.objects.filter(channel=channel).count() == 2

    conflict = {
        "receipt_id": "receipt-conflict",
        "provider_reference": "fake-reference",
        "state": "FAILED",
        "occurred_at": (now + timedelta(seconds=6)).isoformat(),
    }
    conflict_body = b"conflicting final state"
    receipt, created = accept_receipt(
        channel, conflict, conflict_body, now=now + timedelta(seconds=7)
    )
    delivery.refresh_from_db()
    assert created and receipt.outcome == "CONFLICT"
    assert delivery.provider_state == ProviderDeliveryState.UNKNOWN
