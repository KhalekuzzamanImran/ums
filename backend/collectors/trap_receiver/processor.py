from apps.alerts.models import AlertRule, TrapEvent
from apps.alerts.services.lifecycle import AlertLifecycleService
from apps.devices.models import DeviceEndpoint
from django.utils import timezone


class TrapProcessor:
    @classmethod
    def persist_and_process(cls, source_ip, source_port, version, trap_oid, varbinds):
        endpoint = (
            DeviceEndpoint.objects.filter(address=source_ip, protocol="SNMP", is_active=True)
            .select_related("device__organization", "device__site")
            .first()
        )
        event = TrapEvent.objects.create(
            organization=endpoint.device.organization if endpoint else None,
            device=endpoint.device if endpoint else None,
            source_ip=source_ip,
            source_port=source_port,
            version=version,
            trap_oid=trap_oid,
            received_at=timezone.now(),
            varbinds=varbinds,
            processing_status="RECEIVED",
        )
        if endpoint:
            for rule in AlertRule.objects.filter(
                organization=endpoint.device.organization,
                source_type="SNMP_TRAP",
                trap_oid=trap_oid,
                is_active=True,
            ):
                AlertLifecycleService.trigger(
                    rule,
                    device=endpoint.device,
                    title=rule.name,
                    message=f"SNMP trap received: {trap_oid}",
                    context={"trap_event_id": event.id},
                )
            event.processing_status = "PROCESSED"
            event.save(update_fields=["processing_status", "updated_at"])
        else:
            event.processing_status = "IGNORED"
            event.save(update_fields=["processing_status", "updated_at"])
        return event
