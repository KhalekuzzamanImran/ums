from apps.notifications.models import DeliveryStatus, NotificationDelivery
from apps.notifications.services.delivery import (
    DeliveryProviderError,
    NotificationProviderRegistry,
)
from apps.tenancy.worker_scope import scoped_organizations
from celery import shared_task
from django.db.models import F, Q
from django.utils import timezone


@shared_task(name="apps.notifications.tasks.dispatch_pending")
def dispatch_pending(batch_size=100):
    ownership = (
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
    qs = (
        NotificationDelivery.objects.filter(
            ownership, status=DeliveryStatus.PENDING, scheduled_for__lte=timezone.now()
        )
        .select_related("channel", "alert__organization")
        .order_by("scheduled_for", "pk")[:batch_size]
    )
    sent_count = 0
    for delivery in qs:
        claimed = NotificationDelivery.objects.filter(
            ownership,
            pk=delivery.pk,
            status=DeliveryStatus.PENDING,
        ).update(
            status=DeliveryStatus.SENDING,
            attempt_count=F("attempt_count") + 1,
            updated_at=timezone.now(),
        )
        if not claimed:
            continue

        delivery.status = DeliveryStatus.SENDING
        delivery.attempt_count += 1
        try:
            NotificationProviderRegistry.deliver(delivery)
        except DeliveryProviderError:
            delivery.status = DeliveryStatus.FAILED
            delivery.last_error = "DELIVERY_PROVIDER_UNAVAILABLE_OR_UNCONFIRMED"
            delivery.save(update_fields=["status", "last_error", "updated_at"])
            continue

        delivery.status = DeliveryStatus.SENT
        delivery.sent_at = timezone.now()
        delivery.last_error = ""
        delivery.save(update_fields=["status", "sent_at", "updated_at"])
        sent_count += 1
    return sent_count
