from datetime import UTC, datetime, timedelta

from apps.business.services.indicators import _datetime, run_indicator
from apps.organizations.models import Organization
from celery import shared_task
from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone


def closed_interval(as_of, duration_seconds):
    if type(duration_seconds) is not int or not 60 <= duration_seconds <= 86400:
        raise ValueError("Scheduled spans must be between one minute and one day.")
    end = datetime.fromtimestamp(int(as_of.timestamp()) // duration_seconds * duration_seconds, UTC)
    return end - timedelta(seconds=duration_seconds), end


@shared_task(soft_time_limit=50, time_limit=60)
def calculate_indicator(tenant_id, organization_id, formula_id, actor_id, start, end):
    """Trusted scheduler entry point with the same grants as interactive execution."""
    organization = Organization.objects.get(
        public_id=organization_id,
        tenant__public_id=tenant_id,
        tenant__status="ACTIVE",
        is_active=True,
    )
    user = get_user_model().objects.get(public_id=actor_id, is_active=True)
    result = run_indicator(
        user, organization, formula_id, start=_datetime(start), end=_datetime(end)
    )
    return str(result.public_id)


@shared_task
def enqueue_closed_indicator(tenant_id, organization_id, formula_id, actor_id, duration_seconds):
    start, end = closed_interval(timezone.now(), duration_seconds)
    calculate_indicator.delay(
        tenant_id, organization_id, formula_id, actor_id, start.isoformat(), end.isoformat()
    )


@shared_task(soft_time_limit=50, time_limit=60)
def calculate_emissions(tenant_id, organization_id, inventory_id, actor_id, start, end):
    from apps.business.services.emissions import calculate_emission_inventory

    if not settings.ESG_SCHEDULING_ENABLED:
        return None
    organization = Organization.objects.get(
        public_id=organization_id,
        tenant__public_id=tenant_id,
        tenant__status="ACTIVE",
        is_active=True,
    )
    user = get_user_model().objects.get(public_id=actor_id, is_active=True)
    result = calculate_emission_inventory(
        user,
        organization,
        inventory_id,
        start=_datetime(start),
        end=_datetime(end),
    )
    return str(result.public_id)


@shared_task
def enqueue_closed_emissions(tenant_id, organization_id, inventory_id, actor_id, duration_seconds):
    if not settings.ESG_SCHEDULING_ENABLED:
        return
    start, end = closed_interval(timezone.now(), duration_seconds)
    calculate_emissions.delay(
        tenant_id, organization_id, inventory_id, actor_id, start.isoformat(), end.isoformat()
    )
