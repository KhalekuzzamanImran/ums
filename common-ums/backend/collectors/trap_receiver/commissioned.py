import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal, DecimalException, InvalidOperation
from ipaddress import ip_address
from uuid import UUID

from apps.alerts.models import MaintenanceWindow, TrapEvent
from apps.configuration.models import CollectionConfigurationRevision
from apps.devices.models import Device, DeviceEndpoint
from apps.devices.protocol_setup import _oid, commissioning_scope
from apps.metrics.models import SnmpMetricMapping
from apps.tenancy.worker_scope import WorkerScopeError, endpoint_relationships, scoped_organizations
from collectors.trap_receiver.processor import route_trap_alerts
from django.db import transaction
from django.db.models import Q
from django.utils import timezone


def _normalize_varbinds(raw, contracts):
    normalized = []
    for contract in contracts:
        oid = contract["oid"]
        value = raw.get(oid)
        if type(value) not in (int, float, str) or not 1 <= len(str(value)) <= 512:
            raise ValueError("Each published varbind requires a bounded scalar value.")
        if contract["value_type"] == "NUMERIC":
            try:
                value = Decimal(str(value))
                if contract["scale"] is not None:
                    value *= Decimal(contract["scale"])
                if contract["offset"] is not None:
                    value += Decimal(contract["offset"])
                if not value.is_finite():
                    raise InvalidOperation
            except DecimalException as exc:
                raise ValueError("A numeric varbind must normalize to a finite number.") from exc
        else:
            value = contract["state_map"].get(str(value), value)
        normalized.append(
            {
                "oid": oid,
                "measurement": contract["measurement"],
                "unit": contract["unit"],
                "value": str(value),
            }
        )
    return normalized


@transaction.atomic
def process_authenticated_trap(
    *,
    tenant_id,
    endpoint_id,
    receiver,
    authenticated_credential_id,
    revision,
    event_id,
    source_ip,
    source_port,
    enterprise_oid,
    notification_oid,
    varbinds,
    observed_at=None,
):
    """Route a normalized SNMPv3 event from the trusted receiver boundary."""
    received_at = timezone.now()
    if observed_at is not None and (
        not isinstance(observed_at, datetime)
        or timezone.is_naive(observed_at)
        or observed_at > received_at
    ):
        raise ValueError("Trap observation time must be timezone-aware and no later than receipt.")
    if (
        not isinstance(event_id, UUID)
        or type(source_port) is not int
        or not 1 <= source_port <= 65535
        or not _oid(enterprise_oid)
        or not _oid(notification_oid)
        or not isinstance(varbinds, dict)
        or len(varbinds) > 100
        or not all(_oid(oid) for oid in varbinds)
    ):
        raise ValueError("Invalid SNMP trap envelope.")
    endpoint = (
        DeviceEndpoint.objects.select_for_update(of=("self",))
        .select_related(
            "device__organization", "device__site", "device__location", "snmp_trap_config"
        )
        .filter(
            endpoint_relationships(""),
            scoped_organizations("device__organization"),
            device__organization__tenant__public_id=tenant_id,
            pk=endpoint_id,
            protocol="SNMP_TRAP",
            address=str(ip_address(source_ip)),
            credential__public_id=authenticated_credential_id,
            credential__credential_type="SNMP_V3",
            snmp_trap_config__receiver=receiver,
            snmp_trap_config__version="3",
        )
        .first()
    )
    if endpoint is None:
        raise WorkerScopeError("Trap receiver, credential or source is outside the declared scope.")
    device = (
        Device.objects.select_for_update(of=("self",))
        .select_related("organization", "site", "location")
        .get(pk=endpoint.device_id)
    )
    latest = CollectionConfigurationRevision.objects.filter(
        device=endpoint.device,
        snapshot__purpose="commissioning",
        snapshot__endpoint=str(endpoint.public_id),
        snapshot__protocol="SNMP_TRAP",
    ).first()
    config = endpoint.snmp_trap_config
    if (
        latest is None
        or latest.checksum != revision
        or latest.snapshot["scope"] != commissioning_scope(device)
        or not (device.is_active and device.site.is_active and device.organization.is_active)
        or device.site.organization_id != device.organization_id
        or (device.location_id and not device.location.is_active)
        or latest.snapshot["address"] != endpoint.address
        or latest.snapshot["port"] != endpoint.port
        or latest.snapshot["credential"] != str(authenticated_credential_id)
        or latest.snapshot["options"]
        != {
            "receiver": receiver,
            "version": "3",
            "notifications": config.notifications,
        }
    ):
        raise WorkerScopeError("The SNMP trap publication is unavailable or stale.")
    notification = next(
        (
            item
            for item in config.notifications
            if (item["enterprise_oid"], item["notification_oid"])
            == (enterprise_oid, notification_oid)
        ),
        None,
    )
    if notification is None:
        raise WorkerScopeError("Notification is outside the published endpoint profile.")
    by_id = {item["mapping"]: item for item in latest.snapshot["mappings"]}
    contracts = [by_id[mapping] for mapping in notification["mappings"]]
    valid = SnmpMetricMapping.objects.filter(
        public_id__in=notification["mappings"],
        is_active=True,
        device_model_metric__is_active=True,
        device_model_metric__metric__is_active=True,
        device_model_metric__device_model_id=device.device_model_id,
    ).count()
    if valid != len(contracts):
        raise WorkerScopeError("A published trap mapping is no longer active.")

    projected = _normalize_varbinds(varbinds, contracts)
    evidence = [enterprise_oid, notification_oid, projected]
    if observed_at is not None:
        evidence.extend(
            [
                observed_at.astimezone(UTC).isoformat(),
                str(endpoint.public_id),
                str(latest.public_id),
            ]
        )
    digest = hashlib.sha256(
        json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    suppressed = _maintenance_suppresses_alerts(device, observed_at or received_at)
    event, created = TrapEvent.objects.get_or_create(
        device=device,
        receiver_event_id=event_id,
        defaults={
            "organization": device.organization,
            "source_ip": endpoint.address,
            "source_port": source_port,
            "version": "3",
            "trap_oid": notification_oid,
            "enterprise_oid": enterprise_oid,
            "received_at": received_at,
            "observed_at": observed_at,
            "source_endpoint_id": endpoint.public_id,
            "configuration_revision_id": latest.public_id,
            "varbinds": projected,
            "processing_status": "SUPPRESSED" if suppressed else "PROCESSED",
            "receiver_event_digest": digest,
        },
    )
    if (
        event.organization_id != device.organization_id
        or event.receiver_event_digest != digest
        or event.source_endpoint_id not in (None, endpoint.public_id)
        or event.configuration_revision_id not in (None, latest.public_id)
    ):
        raise WorkerScopeError("The receiver event ID was reused for a different trap.")
    if created and not suppressed:
        route_trap_alerts(event, device)
    return event


def _maintenance_suppresses_alerts(device, now):
    applicable = (
        Q(scopes__isnull=True)
        | Q(scopes__device__isnull=True, scopes__site_id=device.site_id)
        | (
            Q(scopes__device=device)
            & (Q(scopes__site__isnull=True) | Q(scopes__site_id=device.site_id))
        )
    )
    return MaintenanceWindow.objects.filter(
        applicable,
        organization_id=device.organization_id,
        is_active=True,
        suppress_alerts=True,
        starts_at__lte=now,
        ends_at__gt=now,
    ).exists()
