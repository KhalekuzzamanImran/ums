from apps.alerts.models import AlertInstance, AlertRule, AlertStatus, TrapEvent
from apps.alerts.services.lifecycle import AlertLifecycleService
from apps.alerts.services.numeric_evaluation import ALERT_FEATURE
from apps.capabilities.effective import effective_capabilities
from apps.devices.models import DeviceEndpoint
from apps.tenancy.worker_scope import WorkerScopeError, device_relationships, scoped_organizations
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone


class TrapProcessor:
    @classmethod
    @transaction.atomic
    def persist_and_process(
        cls, source_ip, source_port, version, trap_oid, varbinds, *, tenant_id, endpoint_id
    ):
        endpoint = (
            DeviceEndpoint.objects.filter(
                device_relationships("device"),
                scoped_organizations("device__organization"),
                device__organization__tenant__public_id=tenant_id,
                pk=endpoint_id,
                address=source_ip,
                protocol="SNMP",
                is_active=True,
            )
            .select_related("device__organization", "device__site")
            .first()
        )
        if endpoint is None:
            raise WorkerScopeError("Trap endpoint is outside the declared tenant.")
        device = endpoint.device
        event = TrapEvent.objects.create(
            organization=device.organization,
            device=device,
            source_ip=source_ip,
            source_port=source_port,
            version=version,
            trap_oid=trap_oid,
            received_at=timezone.now(),
            varbinds=varbinds,
            processing_status="PROCESSED",
        )
        route_trap_alerts(event, device)
        return event


@transaction.atomic
def route_trap_alerts(event, device):
    if event.device_id != device.pk or event.organization_id != device.organization_id:
        raise WorkerScopeError("Trap event is outside the declared device scope.")
    matching_event = Q(trap_oid=event.trap_oid)
    if event.receiver_event_id and event.trap_oid:
        matching_event |= Q(trap_clear_oid=event.trap_oid)
    rules = (
        AlertRule.objects.select_for_update()
        .filter(
            matching_event,
            Q(site__isnull=True) | Q(site=device.site),
            Q(device__isnull=True) | Q(device=device),
            organization=device.organization,
            source_type="SNMP_TRAP",
            is_active=True,
        )
        .order_by("pk")
    )
    for rule in rules:
        if (
            event.observed_at is None
            and TrapEvent.objects.filter(
                device=device,
                organization_id=device.organization_id,
                trap_oid__in=(rule.trap_oid, rule.trap_clear_oid),
                observed_at__isnull=False,
            ).exists()
        ):
            continue
        if rule.trap_clear_oid or event.observed_at is not None:
            if (
                not event.receiver_event_id
                or not settings.ALERT_MONITORING_ENABLED
                or ALERT_FEATURE not in effective_capabilities(device.organization.tenant).features
            ):
                continue
            alert = (
                AlertInstance.objects.select_for_update()
                .filter(rule=rule, device=device)
                .order_by("-pk")
                .first()
            )
            if alert and (
                alert.organization_id != device.organization_id or alert.site_id != device.site_id
            ):
                continue
            if event.observed_at is not None:
                if not _ordered_trap(rule, event, alert):
                    continue
            elif alert and event.received_at <= (alert.resolved_at or alert.last_triggered_at):
                continue
            if event.trap_oid == rule.trap_clear_oid:
                if alert and alert.status in (AlertStatus.OPEN, AlertStatus.ACKNOWLEDGED):
                    AlertLifecycleService.resolve(
                        alert, details={"trap_event": str(event.public_id)}
                    )
                continue
        AlertLifecycleService.trigger(
            rule,
            device=device,
            title=rule.name,
            message=f"SNMP trap received: {event.trap_oid}",
            context={
                "trap_event_id": event.id,
                **({"trap_stream": _stream(event)} if event.observed_at is not None else {}),
            },
            occurrence_details={"trap_event": str(event.public_id)},
        )


def _stream(event):
    return [str(event.source_endpoint_id), event.enterprise_oid]


def _ordered_trap(rule, event, alert):
    if (
        alert
        and not alert.context.get("trap_stream")
        and event.observed_at <= (alert.resolved_at or alert.last_triggered_at)
    ):
        # A legacy incident has only a processing-time boundary.
        return False
    if (
        alert
        and alert.status in (AlertStatus.OPEN, AlertStatus.ACKNOWLEDGED)
        and alert.context.get("trap_stream") != _stream(event)
    ):
        return False
    return (
        not TrapEvent.objects.filter(
            organization_id=event.organization_id,
            device_id=event.device_id,
            source_endpoint_id=event.source_endpoint_id,
            enterprise_oid=event.enterprise_oid,
            trap_oid__in=(rule.trap_oid, rule.trap_clear_oid),
            observed_at__gte=event.observed_at,
        )
        .exclude(pk=event.pk)
        .exists()
    )
