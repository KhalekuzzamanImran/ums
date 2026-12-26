from datetime import timedelta

from apps.alerts.models import AlertOccurrence
from apps.licensing.continuity import platform_operation_allowed
from apps.notifications.models import (
    DeliveryStatus,
    NotificationDelivery,
    NotificationOccurrenceRouting,
)
from apps.notifications.services.reliable_delivery import (
    MAX_ATTEMPTS,
    attempt_delivery,
    claim_delivery,
    delivery_ownership,
    recover_expired_deliveries,
)
from apps.notifications.services.routing import (
    RoutingConfigurationError,
    RoutingLimitExceeded,
    enqueue_occurrence,
)
from apps.tenancy.models import Tenant
from apps.tenancy.worker_scope import scoped_organizations
from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone


@shared_task(name="apps.notifications.tasks.dispatch_pending", soft_time_limit=50, time_limit=60)
def dispatch_pending(batch_size=100):
    if type(batch_size) is not int or not 1 <= batch_size <= 100:
        raise ValueError("Use a notification batch size from 1 to 100.")
    if not settings.NOTIFICATION_DELIVERY_ENABLED:
        return 0
    now = timezone.now()
    recover_expired_deliveries(batch_size)
    candidates = list(
        NotificationDelivery.objects.filter(
            delivery_ownership(),
            status=DeliveryStatus.PENDING,
            scheduled_for__lte=now,
            recipient_user__isnull=False,
            attempt_count__lt=MAX_ATTEMPTS,
        )
        .order_by("scheduled_for", "pk")
        .values_list("pk", "alert__organization__tenant_id")[:batch_size]
    )
    tenants = Tenant.objects.in_bulk({tenant_id for _, tenant_id in candidates})
    allowed = {
        tenant_id: platform_operation_allowed(tenant, "notifications")
        for tenant_id, tenant in tenants.items()
    }
    # Deliveries for tenants whose license refuses notifications stay PENDING, unclaimed.
    candidates = [delivery_id for delivery_id, tenant_id in candidates if allowed.get(tenant_id)]
    sent_count = 0
    for delivery_id in candidates:
        delivery = claim_delivery(delivery_id, now=timezone.now())
        if delivery and attempt_delivery(delivery):
            sent_count += 1
    return sent_count


@shared_task(
    name="apps.notifications.tasks.route_recent_occurrences", soft_time_limit=25, time_limit=30
)
@transaction.atomic
def route_recent_occurrences():
    if not settings.NOTIFICATION_ROUTING_ENABLED:
        return 0
    occurrences = (
        AlertOccurrence.objects.select_for_update(skip_locked=True, of=("self",))
        .filter(
            scoped_organizations("alert__organization"),
            notification_routing__isnull=True,
            alert__context__ownership__isnull=False,
            occurred_at__gte=timezone.now() - timedelta(days=1),
        )
        .select_related("alert__organization__tenant")
        .order_by("pk")[:100]
    )
    routed = 0
    for occurrence in occurrences:
        if not platform_operation_allowed(occurrence.alert.organization.tenant, "notifications"):
            # Left unrouted (not discarded): routing resumes if a valid license returns.
            continue
        try:
            count = enqueue_occurrence(
                occurrence.alert.organization.tenant.public_id, occurrence.public_id
            )
        except RoutingConfigurationError:
            NotificationOccurrenceRouting.objects.create(
                occurrence=occurrence, outcome="INVALID_TEMPLATE"
            )
            continue
        except RoutingLimitExceeded:
            NotificationOccurrenceRouting.objects.create(
                occurrence=occurrence, outcome="LIMIT_EXCEEDED"
            )
            continue
        NotificationOccurrenceRouting.objects.create(
            occurrence=occurrence, deliveries_created=count
        )
        routed += count
    return routed
