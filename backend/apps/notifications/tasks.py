from apps.notifications.models import DeliveryStatus, NotificationDelivery
from celery import shared_task
from django.utils import timezone


@shared_task(name="apps.notifications.tasks.dispatch_pending")
def dispatch_pending(batch_size=100):
    # Provider delivery is isolated behind channel configuration; this marks work for adapters.
    qs = NotificationDelivery.objects.filter(
        status=DeliveryStatus.PENDING, scheduled_for__lte=timezone.now()
    ).order_by("scheduled_for")[:batch_size]
    count = 0
    for delivery in qs:
        delivery.status = DeliveryStatus.SENDING
        delivery.attempt_count += 1
        delivery.save(update_fields=["status", "attempt_count", "updated_at"])
        # A provider adapter can replace this deterministic no-op sink in deployment-specific code.
        delivery.status = DeliveryStatus.SENT
        delivery.sent_at = timezone.now()
        delivery.save(update_fields=["status", "sent_at", "updated_at"])
        count += 1
    return count
