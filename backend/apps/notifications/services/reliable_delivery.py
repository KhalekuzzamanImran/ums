from datetime import timedelta
from uuid import uuid4

from apps.notifications.models import (
    DeliveryStatus,
    NotificationAttempt,
    NotificationDelivery,
    ProviderDeliveryState,
)
from apps.notifications.services.delivery import (
    DeliveryProviderError,
    NotificationProviderRegistry,
    RetryableDeliveryError,
)
from apps.notifications.services.routing import delivery_address
from apps.tenancy.worker_scope import scoped_organizations
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

MAX_ATTEMPTS = 4
LEASE = timedelta(minutes=2)
RETRY_DELAY = 30


def delivery_ownership():
    return (
        scoped_organizations("alert__organization")
        & Q(channel__organization_id=F("alert__organization_id"), channel__is_active=True)
        & (
            Q(channel__credential__isnull=True)
            | Q(
                channel__credential__organization_id=F("alert__organization_id"),
                channel__credential__is_active=True,
            )
        )
    )


@transaction.atomic
def claim_delivery(delivery_id, *, now):
    claim = uuid4()
    claimed = NotificationDelivery.objects.filter(
        delivery_ownership(),
        pk=delivery_id,
        status=DeliveryStatus.PENDING,
        scheduled_for__lte=now,
        recipient_user__isnull=False,
        attempt_count__lt=MAX_ATTEMPTS,
    ).update(
        status=DeliveryStatus.SENDING,
        claim_id=claim,
        claim_expires_at=now + LEASE,
        attempt_count=F("attempt_count") + 1,
        updated_at=now,
    )
    if not claimed:
        return None
    delivery = NotificationDelivery.objects.select_related(
        "channel",
        "recipient_user",
        "alert__organization__tenant",
        "alert__device__site",
        "alert__device__location",
        "alert__rule",
    ).get(pk=delivery_id, claim_id=claim)
    NotificationAttempt.objects.create(delivery=delivery, number=delivery.attempt_count)
    return delivery


@transaction.atomic
def finish_delivery(delivery, status, outcome, *, now, reference="", recovery=False):
    # Never let an expired or superseded worker overwrite a newer outcome.
    updates = {
        "status": status,
        "last_error": "" if status == DeliveryStatus.SENT else outcome,
        "claim_id": None,
        "claim_expires_at": None,
        "updated_at": now,
    }
    if status == DeliveryStatus.SENT:
        updates.update(
            sent_at=now,
            provider_reference=reference,
            provider_state=ProviderDeliveryState.ACCEPTED,
            provider_state_at=now,
        )
    elif status == DeliveryStatus.PENDING:
        updates["scheduled_for"] = now + timedelta(
            seconds=RETRY_DELAY * 2 ** (delivery.attempt_count - 1)
        )
    owned = NotificationDelivery.objects.filter(
        pk=delivery.pk,
        status=DeliveryStatus.SENDING,
        claim_id=delivery.claim_id,
    )
    if not recovery:
        owned = owned.filter(claim_expires_at__gt=now)
    finalized = owned.update(**updates)
    if finalized:
        NotificationAttempt.objects.filter(
            delivery=delivery, number=delivery.attempt_count, outcome="CLAIMED"
        ).update(outcome=outcome, finished_at=now, updated_at=now)
    return bool(finalized)


def attempt_delivery(delivery):
    try:
        if not NotificationDelivery.objects.filter(
            delivery_ownership(),
            pk=delivery.pk,
            status=DeliveryStatus.SENDING,
            claim_id=delivery.claim_id,
            claim_expires_at__gt=timezone.now(),
        ).exists():
            raise PermissionDenied
        delivery.recipient = delivery_address(delivery)
        receipt = NotificationProviderRegistry.deliver(delivery)
    except PermissionDenied:
        finish_delivery(delivery, DeliveryStatus.SUPPRESSED, "SCOPE_OR_STATE", now=timezone.now())
        return False
    except RetryableDeliveryError:
        retry = (
            delivery.attempt_count < MAX_ATTEMPTS
            and NotificationProviderRegistry.supports_retry(delivery.channel.channel_type)
        )
        finish_delivery(
            delivery,
            DeliveryStatus.PENDING if retry else DeliveryStatus.FAILED,
            "TRANSIENT_PROVIDER" if retry else "RETRY_UNAVAILABLE",
            now=timezone.now(),
        )
        return False
    except DeliveryProviderError:
        finish_delivery(delivery, DeliveryStatus.FAILED, "PROVIDER_UNCONFIRMED", now=timezone.now())
        return False
    return finish_delivery(
        delivery,
        DeliveryStatus.SENT,
        "PROVIDER_ACCEPTED",
        now=timezone.now(),
        reference=receipt.provider_reference,
    )


@transaction.atomic
def recover_expired_deliveries(batch_size=100):
    now = timezone.now()
    expired = list(
        NotificationDelivery.objects.select_for_update(skip_locked=True, of=("self",))
        .filter(status=DeliveryStatus.SENDING, claim_expires_at__lte=now, claim_id__isnull=False)
        .select_related("channel")
        .order_by("claim_expires_at", "pk")[:batch_size]
    )
    for delivery in expired:
        retry = (
            delivery.attempt_count < MAX_ATTEMPTS
            and NotificationProviderRegistry.supports_retry(delivery.channel.channel_type)
        )
        finish_delivery(
            delivery,
            DeliveryStatus.PENDING if retry else DeliveryStatus.FAILED,
            "CLAIM_EXPIRED",
            now=now,
            recovery=True,
        )
    return len(expired)
