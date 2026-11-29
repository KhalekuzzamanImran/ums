from apps.alerts.models import AlertRule, TrapEvent
from apps.alerts.services.lifecycle import AlertLifecycleService
from apps.devices.models import DeviceEndpoint
from apps.tenancy.worker_scope import WorkerScopeError, device_relationships, scoped_organizations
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


def route_trap_alerts(event, device):
    for rule in AlertRule.objects.filter(
        Q(site__isnull=True) | Q(site=device.site),
        Q(device__isnull=True) | Q(device=device),
        organization=device.organization,
        source_type="SNMP_TRAP",
        trap_oid=event.trap_oid,
        is_active=True,
    ):
        AlertLifecycleService.trigger(
            rule,
            device=device,
            title=rule.name,
            message=f"SNMP trap received: {event.trap_oid}",
            context={"trap_event_id": event.id},
        )
