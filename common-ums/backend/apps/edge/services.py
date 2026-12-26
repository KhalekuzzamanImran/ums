import hashlib
import hmac
import json
import re
import secrets
from datetime import UTC, timedelta
from math import isfinite
from uuid import UUID

from apps.audit.services.writer import AuditWriter
from apps.capabilities.effective import (
    BMS_EDGE,
    EDGE_FEATURES,
    PROTOCOL_FEATURES,
    effective_capabilities,
)
from apps.capabilities.services import tenant_capabilities
from apps.configuration.models import CollectionConfigurationRevision, DeviceCollectionAssignment
from apps.devices.models import BacnetController, DeviceEndpoint
from apps.edge.models import EdgeAssignment, EdgeCollector, EdgeReceipt, EdgeRevision
from apps.licensing import continuity
from apps.metrics.models import ModbusMetricMapping, MqttMetricMapping, SnmpMetricMapping
from apps.organizations.models import Site
from apps.scheduler.models import CollectionSchedule
from apps.telemetry.envelopes import TelemetryEnvelope
from apps.telemetry.models import QualityCode
from apps.telemetry.services.ingestion import TelemetryIngestionService
from apps.tenancy.models import Tenant
from apps.tenancy.worker_scope import (
    WorkerScopeError,
    device_relationships,
    scoped_organizations,
)
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

TOKEN_FORMAT = re.compile(r"[A-Za-z0-9_-]{43}")


def _digest(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _platform(actor):
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied


def _collector_query():
    return EdgeCollector.objects.filter(
        scoped_organizations("site__organization"),
        site__is_active=True,
        is_active=True,
    ).select_related("site__organization__tenant")


@transaction.atomic
def register_collector(*, actor, tenant_id, site_id, name):
    _platform(actor)
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
        raise ValueError("Collector name must contain 1 to 120 characters.")
    tenant = Tenant.objects.select_for_update().get(public_id=tenant_id, status="ACTIVE")
    continuity.require(tenant, "collector_allocation")
    site = Site.objects.get(
        scoped_organizations("organization"),
        organization__tenant=tenant,
        public_id=site_id,
        is_active=True,
    )
    enabled = effective_capabilities(tenant)
    if (
        not EDGE_FEATURES & enabled.features.keys()
        or _collector_query().filter(site__organization__tenant=tenant).count()
        >= enabled.collector_capacity
    ):
        raise PermissionDenied("Collector entitlement or capacity unavailable.")
    token = secrets.token_urlsafe(32)
    collector = EdgeCollector.objects.create(
        site=site, name=name.strip(), token_digest=_digest(token)
    )
    _audit(actor, collector, "REGISTER")
    return collector, token


def _audit(actor, collector, action):
    AuditWriter.write(
        actor_user=actor,
        category="EDGE",
        action=action,
        organization=collector.site.organization,
        object_type="EdgeCollector",
        object_id=str(collector.public_id),
    )


@transaction.atomic
def change_credential(*, actor, tenant_id, collector_id, revoke=False):
    _platform(actor)
    collector = (
        _collector_query()
        .select_for_update(of=("self",))
        .get(site__organization__tenant__public_id=tenant_id, public_id=collector_id)
    )
    if not revoke:
        # Revocation is always possible; rotation maintains existing configuration.
        continuity.require(collector.site.organization.tenant, "config_maintenance")
    token = None if revoke else secrets.token_urlsafe(32)
    collector.token_digest = _digest(token) if token else ""
    collector.is_active = not revoke
    collector.save(update_fields=["token_digest", "is_active", "updated_at"])
    if revoke:
        owned = collector.assignments.filter(is_active=True)
        DeviceEndpoint.objects.filter(
            pk__in=owned.filter(endpoint__isnull=False).values("endpoint_id")
        ).update(is_active=False)
        owned.update(is_active=False)
    _audit(actor, collector, "REVOKE" if revoke else "ROTATE")
    return token


def _allocated_devices(assignments):
    rows = assignments.values_list("controller__endpoint__device_id", "endpoint__device_id")
    return {controller or endpoint for controller, endpoint in rows}


def protocol_allowed(tenant, protocol, operation="collection"):
    """Raise unless the tenant selected the protocol's feature, its license grants it, and
    the license state permits the operation (fail closed without trusted evidence)."""
    feature = PROTOCOL_FEATURES.get(protocol)
    if feature is None or feature not in tenant_capabilities(tenant)[1]:
        raise PermissionDenied("Tenant disabled edge collection for this protocol.")
    continuity.require(tenant, operation)
    if feature not in effective_capabilities(tenant).features:
        raise PermissionDenied("The current license does not permit this protocol.")


def _controllers(collector):
    return BacnetController.objects.filter(
        device_relationships("endpoint__device"),
        endpoint__device__site=collector.site,
        endpoint__device__organization_id=collector.site.organization_id,
        endpoint__is_active=True,
        endpoint__protocol="BACNET_IP",
    ).select_related("endpoint__device")


@transaction.atomic
def publish_controller(*, actor, tenant_id, collector_id, controller_id, additive=False):
    _platform(actor)
    tenant = Tenant.objects.select_for_update().get(public_id=tenant_id, status="ACTIVE")
    collector = (
        _collector_query()
        .select_for_update(of=("self",))
        .get(public_id=collector_id, site__organization__tenant=tenant)
    )
    controller = _controllers(collector).get(public_id=controller_id)
    controller.clean()
    device = controller.endpoint.device
    prior_scopes = (
        EdgeRevision.objects.filter(payload__controller_id=str(controller.public_id))
        .values_list("collector__site_id", "payload__device_location_id")
        .distinct()
    )
    if any(scope != (device.site_id, device.location_id) for scope in prior_scopes):
        raise ValueError("Previously published controllers require a reviewed location transfer.")
    enabled = effective_capabilities(tenant)
    assignments = EdgeAssignment.objects.filter(
        collector__site__organization__tenant=tenant, is_active=True
    )
    assignment = assignments.filter(collector=collector, controller=controller).first()
    continuity.require(tenant, "config_maintenance" if assignment else "device_allocation")
    if BMS_EDGE not in enabled.features or (
        assignment is None and len(_allocated_devices(assignments)) >= enabled.device_capacity
    ):
        raise PermissionDenied("Device entitlement or capacity unavailable.")
    if (
        EdgeAssignment.objects.filter(controller=controller, is_active=True)
        .exclude(collector=collector)
        .exists()
    ):
        raise ValueError("Controller already has an active collector.")
    if additive and collector.revisions.filter(payload__version=1).exists():
        raise ValueError("Provision a dedicated multi-controller collector before publication.")
    if not additive and collector.revisions.filter(payload__version=2).exists():
        raise ValueError("Use assignment publication for this multi-controller collector.")
    points = list(
        controller.points.filter(is_active=True, metric__isnull=False)
        .select_related("metric__metric", "location")
        .order_by("pk")[:1001]
    )
    if (
        not points
        or len(points) > 1000
        or len({point.metric_id for point in points}) != len(points)
    ):
        raise ValueError("Publish 1 to 1,000 points with distinct metric mappings.")
    for point in points:
        point.clean()
        if point.location_id not in (None, controller.endpoint.device.location_id):
            raise ValueError("Point location must match the device location.")
        if not point.metric.is_active or not point.metric.metric.is_active:
            raise ValueError("Point metric is inactive.")
    if not additive:
        collector.assignments.filter(is_active=True).exclude(controller=controller).update(
            is_active=False
        )
    if assignment is None:
        assignment = EdgeAssignment.objects.create(collector=collector, controller=controller)
    previous = collector.revisions.order_by("-number").first()
    revision = EdgeRevision.objects.create(
        collector=collector,
        number=previous.number + 1 if previous else 1,
        payload={
            "version": 2 if additive else 1,
            "controller_id": str(controller.public_id),
            "device_location_id": controller.endpoint.device.location_id,
            "ownership": _snapshot_scope(collector, device),
            "assignment_id": str(assignment.public_id),
            "host": controller.host,
            "port": controller.port,
            "instance": controller.device_instance,
            "network": controller.network_number,
            "timeout_ms": controller.timeout_ms,
            "interval_seconds": controller.interval_seconds,
            "retries": controller.retries,
            "bulk_read": controller.bulk_read,
            "read_only": True,
            "points": [
                {
                    "id": str(point.public_id),
                    "metric_id": point.metric_id,
                    "object_type": point.object_type,
                    "object_instance": point.object_instance,
                    "property_identifier": point.property_identifier,
                    "name": point.name,
                    "kind": point.metric.metric.value_type,
                    "scale": str(point.scale),
                    "offset": str(point.offset),
                }
                for point in points
            ],
        },
    )
    _audit(actor, collector, "PUBLISH")
    return revision


MAPPING_MODELS = {
    "MODBUS_TCP": ModbusMetricMapping,
    "MODBUS_RTU": ModbusMetricMapping,
    "MODBUS_RTU_TCP": ModbusMetricMapping,
    "SNMP": SnmpMetricMapping,
    "SNMP_TRAP": SnmpMetricMapping,
    "MQTT": MqttMetricMapping,
}
EVENT_LIMIT = 100
SNAPSHOT_KEYS = (
    "address",
    "port",
    "options",
    "collection",
    "gateway",
    "max_concurrency",
    "framing",
)


@transaction.atomic
def publish_endpoint(*, actor, tenant_id, collector_id, endpoint_id):
    """Hand a commissioned non-BACnet endpoint to a multi-controller collector.

    The payload is derived from the device's current published commissioning snapshot, so
    the collector receives exactly the reviewed options, credential reference and mappings.
    Creating the assignment activates the endpoint for collector-originated ingestion.
    """
    _platform(actor)
    tenant = Tenant.objects.select_for_update().get(public_id=tenant_id, status="ACTIVE")
    collector = (
        _collector_query()
        .select_for_update(of=("self",))
        .get(public_id=collector_id, site__organization__tenant=tenant)
    )
    if collector.revisions.filter(payload__version=1).exists():
        raise ValueError("Provision a dedicated multi-controller collector before publication.")
    endpoint = (
        DeviceEndpoint.objects.select_for_update(of=("self",))
        .select_related("device__organization__tenant", "device__site", "device__location")
        .get(
            device_relationships("device"),
            public_id=endpoint_id,
            protocol__in=MAPPING_MODELS.keys(),
            device__site=collector.site,
            device__organization_id=collector.site.organization_id,
            device__is_active=True,
        )
    )
    device = endpoint.device
    if device.location_id and not device.location.is_active:
        raise ValueError("The device location must be active.")
    enabled = effective_capabilities(tenant)
    if PROTOCOL_FEATURES[endpoint.protocol] not in enabled.features:
        raise PermissionDenied("Protocol entitlement unavailable.")
    assignments = EdgeAssignment.objects.filter(
        collector__site__organization__tenant=tenant, is_active=True
    )
    assignment = assignments.filter(collector=collector, endpoint=endpoint).first()
    continuity.require(tenant, "config_maintenance" if assignment else "device_allocation")
    if assignment is None and len(_allocated_devices(assignments)) >= enabled.device_capacity:
        raise PermissionDenied("Device capacity unavailable.")
    if assignments.filter(endpoint=endpoint).exclude(collector=collector).exists():
        raise ValueError("Endpoint already has an active collector.")
    if (
        DeviceCollectionAssignment.objects.filter(device=device, is_active=True).exists()
        or CollectionSchedule.objects.filter(device=device, is_active=True).exists()
        or assignments.filter(controller__endpoint__device=device).exists()
    ):
        raise ValueError("Existing collection ownership requires a reviewed cutover.")
    commissioned = (
        CollectionConfigurationRevision.objects.filter(device=device).order_by("-revision").first()
    )
    snapshot = commissioned.snapshot if commissioned else {}
    if (
        snapshot.get("purpose") != "commissioning"
        or snapshot.get("endpoint") != str(endpoint.public_id)
        or snapshot.get("protocol") != endpoint.protocol
        or snapshot.get("contract_version") != 1
    ):
        raise ValueError("Publish the reviewed commissioning manifest for this endpoint first.")
    mappings = {
        str(row.public_id): row
        for row in MAPPING_MODELS[endpoint.protocol]
        .objects.filter(
            public_id__in=[mapping["mapping"] for mapping in snapshot["mappings"]],
            device_model_metric__device_model_id=device.device_model_id,
            is_active=True,
            device_model_metric__is_active=True,
            device_model_metric__metric__is_active=True,
        )
        .select_related("device_model_metric__metric")
    }
    if not snapshot["mappings"] or len(mappings) != len(snapshot["mappings"]):
        raise ValueError("Every commissioned mapping must remain active. Recommission if needed.")
    points = []
    for mapping in snapshot["mappings"]:
        row = mappings[mapping["mapping"]]
        protocol_fields = {
            key: value
            for key, value in mapping.items()
            if key not in {"mapping", "measurement", "unit", "scale", "offset"}
        }
        points.append(
            {
                **protocol_fields,
                "id": mapping["mapping"],
                "metric_id": row.device_model_metric_id,
                "measurement": mapping["measurement"],
                "kind": row.device_model_metric.metric.value_type,
                "unit": mapping["unit"],
                # No declared transform is the identity, not a substituted value.
                "scale": mapping["scale"] if mapping["scale"] is not None else "1",
                "offset": mapping["offset"] if mapping["offset"] is not None else "0",
            }
        )
    if assignment is None:
        assignment = EdgeAssignment.objects.create(collector=collector, endpoint=endpoint)
    if not endpoint.is_active:
        endpoint.is_active = True
        endpoint.save(update_fields=["is_active", "updated_at"])
    previous = collector.revisions.order_by("-number").first()
    revision = EdgeRevision.objects.create(
        collector=collector,
        number=previous.number + 1 if previous else 1,
        payload={
            "version": 2,
            "protocol": endpoint.protocol,
            "endpoint_id": str(endpoint.public_id),
            "device_location_id": device.location_id,
            "ownership": _snapshot_scope(collector, device),
            "assignment_id": str(assignment.public_id),
            "commissioning_revision": commissioned.revision,
            "commissioning_checksum": commissioned.checksum,
            **{key: snapshot[key] for key in SNAPSHOT_KEYS if key in snapshot},
            "credential_ref": snapshot["credential"],
            "read_only": True,
            "points": points,
        },
    )
    _audit(actor, collector, "PUBLISH_ENDPOINT")
    return revision


@transaction.atomic
def remove_assignment(*, actor, tenant_id, collector_id, assignment_id):
    _platform(actor)
    collector = (
        _collector_query()
        .select_for_update(of=("self",))
        .get(public_id=collector_id, site__organization__tenant__public_id=tenant_id)
    )
    if not collector.revisions.filter(payload__version=2).exists():
        raise ValueError("Selective removal requires multi-controller publication.")
    assignment = collector.assignments.get(public_id=assignment_id)
    if assignment.is_active:
        assignment.is_active = False
        assignment.save(update_fields=["is_active", "updated_at"])
        if assignment.endpoint_id:
            DeviceEndpoint.objects.filter(pk=assignment.endpoint_id).update(is_active=False)
        _audit(actor, collector, "REMOVE_ASSIGNMENT")


def _authenticate(collector_id, token, *, lock=True):
    if not isinstance(token, str) or not TOKEN_FORMAT.fullmatch(token):
        raise PermissionDenied("Invalid edge credential.")
    query = _collector_query().filter(public_id=collector_id)
    if lock:
        query = query.select_for_update(of=("self",))
    collector = query.first()
    if collector is None or not hmac.compare_digest(collector.token_digest, _digest(token)):
        raise PermissionDenied("Invalid edge credential.")
    return collector


def verified_collector_scope(collector_id, token):
    """Identify the authenticated collector and tenant without taking a write lock."""
    collector = _authenticate(collector_id, token, lock=False)
    return collector.site.organization.tenant.public_id, collector.public_id


def _snapshot_scope(collector, device):
    return {
        "tenant": str(collector.site.organization.tenant.public_id),
        "organization": str(device.organization.public_id),
        "site": str(device.site.public_id),
        "device": str(device.public_id),
        "location": str(device.location.public_id) if device.location_id else None,
    }


def _current_configuration(collector, assignment_id=None, operation="collection"):
    tenant = collector.site.organization.tenant
    if assignment_id is None:
        protocol_allowed(tenant, "BACNET_IP", operation)
    revisions = collector.revisions.all()
    if assignment_id is not None:
        revisions = revisions.filter(payload__assignment_id=str(assignment_id), payload__version=2)
    else:
        revisions = revisions.filter(payload__version=1)
    revision = revisions.order_by("-number").first()
    if revision is None:
        raise ValueError("No published configuration.")
    protocol = revision.payload.get("protocol", "BACNET_IP")
    protocol_allowed(tenant, protocol, operation)
    if protocol != "BACNET_IP":
        return revision, _owned_endpoint(collector, revision)
    assignment = {
        "edgeassignment__collector": collector,
        "edgeassignment__is_active": True,
    }
    if "assignment_id" in revision.payload:
        assignment["edgeassignment__public_id"] = revision.payload["assignment_id"]
    ownership = (
        _controllers(collector)
        .filter(public_id=revision.payload["controller_id"], **assignment)
        .first()
    )
    if (
        ownership is None
        or ownership.endpoint.device.location_id != revision.payload["device_location_id"]
        or (
            "ownership" in revision.payload
            and revision.payload["ownership"]
            != _snapshot_scope(collector, ownership.endpoint.device)
        )
    ):
        raise PermissionDenied(
            "Controller assignment is no longer active at the published location."
        )
    return revision, ownership


def _owned_endpoint(collector, revision):
    endpoint = (
        DeviceEndpoint.objects.filter(
            device_relationships("device"),
            public_id=revision.payload["endpoint_id"],
            protocol=revision.payload["protocol"],
            device__site=collector.site,
            device__organization_id=collector.site.organization_id,
            edge_assignments__collector=collector,
            edge_assignments__is_active=True,
            edge_assignments__public_id=revision.payload["assignment_id"],
            is_active=True,
        )
        .select_related("device__organization__tenant", "device__site", "device__location")
        .first()
    )
    if (
        endpoint is None
        or endpoint.device.location_id != revision.payload["device_location_id"]
        or revision.payload["ownership"] != _snapshot_scope(collector, endpoint.device)
    ):
        raise PermissionDenied("Endpoint assignment is no longer active at the published location.")
    return endpoint


def _endpoint_of(target):
    return target if isinstance(target, DeviceEndpoint) else target.endpoint


@transaction.atomic
def configuration(collector_id, token):
    revision, _ = _current_configuration(_authenticate(collector_id, token))
    return {"revision": revision.number, **revision.payload}


def _configuration_checksum(revision):
    content = json.dumps(
        {"revision": revision.number, **revision.payload}, sort_keys=True, separators=(",", ":")
    )
    return _digest(content)


@transaction.atomic
def assignment_configuration(collector_id, token, assignment_id, *, protocol_route=False):
    revision, _ = _current_configuration(_authenticate(collector_id, token), assignment_id)
    if ("protocol" in revision.payload) != protocol_route:
        raise ValueError(
            "Use the protocol configuration route for non-BACnet assignments."
            if not protocol_route
            else "Use the BACnet configuration route for this assignment."
        )
    return {
        "revision": revision.number,
        **revision.payload,
        "checksum": _configuration_checksum(revision),
    }


@transaction.atomic
def acknowledge(collector_id, token, number, *, assignment_id=None, checksum=None):
    revision, _ = _current_configuration(_authenticate(collector_id, token), assignment_id)
    if assignment_id is not None and checksum != _configuration_checksum(revision):
        raise ValueError("Configuration checksum mismatch.")
    if revision.number != number:
        raise ValueError("Revision is no longer current.")
    if revision.acknowledged_at is None:
        revision.acknowledged_at = timezone.now()
        revision.save(update_fields=["acknowledged_at", "updated_at"])


@transaction.atomic
def heartbeat(collector_id, token):
    collector = _authenticate(collector_id, token)
    collector.last_heartbeat_at = timezone.now()
    collector.save(update_fields=["last_heartbeat_at", "updated_at"])


def _envelopes(rows, points, endpoint, now, *, effective_at, superseded_at):
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {
            "point_id",
            "observed_at",
            "quality",
            "value",
        }:
            raise ValueError("Invalid observation fields.")
        point = points.get(row["point_id"]) if isinstance(row["point_id"], str) else None
        timestamp = row["observed_at"]
        observed = parse_datetime(timestamp) if isinstance(timestamp, str) else None
        if (
            point is None
            or observed is None
            or timezone.is_naive(observed)
            or not (now - timedelta(hours=72) <= observed <= now + timedelta(minutes=5))
        ):
            raise ValueError("Invalid point or timestamp outside the ingestion window.")
        if observed < effective_at or (superseded_at and observed >= superseded_at):
            raise ValueError("Observation is outside the acknowledged revision interval.")
        value, quality = row["value"], row["quality"]
        if quality not in QualityCode.values:
            raise ValueError("Unknown measurement quality.")
        common = dict(
            device_id=endpoint.device_id,
            device_model_metric_id=point["metric_id"],
            observed_at=observed.astimezone(UTC),
            quality=quality,
            source_protocol=endpoint.protocol,
        )
        if point["kind"] == "NUMERIC":
            scale, offset = float(point["scale"]), float(point["offset"])
            if type(value) not in (int, float) or not -1e300 <= value <= 1e300:
                raise ValueError("Expected a bounded numeric value.")
            value = value * scale + offset
            if not isfinite(value):
                raise ValueError("Transformed value is not finite.")
            yield TelemetryEnvelope.numeric(value=value, **common)
        elif point["kind"] == "STATE" and isinstance(value, str) and 1 <= len(value) <= 512:
            yield TelemetryEnvelope.state(value=value, **common)
        else:
            raise ValueError("Expected a state value.")


@transaction.atomic
def ingest_batch(collector_id, token, *, batch_id: UUID, number: int, rows: list):
    collector = _authenticate(collector_id, token)
    if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
        raise ValueError("A batch must contain 1 to 500 observations.")
    canonical = json.dumps([number, rows], sort_keys=True, separators=(",", ":"), allow_nan=False)
    if len(canonical) > 512000:
        raise ValueError("Batch exceeds the size limit.")
    digest = _digest(canonical)
    receipt = EdgeReceipt.objects.filter(collector=collector, batch_id=batch_id).first()
    if receipt is not None:
        if receipt.payload_digest != digest:
            raise ValueError("Batch identifier was already used for different observations.")
        return receipt.acknowledgment
    result = _ingest_revision(collector, number, rows, None)
    acknowledgment = {
        "batch_id": str(batch_id),
        "accepted": len(rows),
        "inserted": result.inserted,
        "duplicates": result.duplicates,
        "rejected": result.rejected,
    }
    EdgeReceipt.objects.create(
        collector=collector, batch_id=batch_id, payload_digest=digest, acknowledgment=acknowledgment
    )
    return acknowledgment


def _ingest_revision(collector, number, rows, assignment_id):
    current_revision, target = _current_configuration(collector, assignment_id, "ingestion")
    endpoint = _endpoint_of(target)
    key = "endpoint_id" if "protocol" in current_revision.payload else "controller_id"
    revision = collector.revisions.filter(number=number, acknowledged_at__isnull=False).first()
    if (
        revision is None
        or revision.payload.get("ownership") != _snapshot_scope(collector, endpoint.device)
        or revision.payload.get(key) != current_revision.payload[key]
        or not revision.payload.get("assignment_id")
        or revision.payload["assignment_id"] != current_revision.payload.get("assignment_id")
    ):
        raise ValueError("Acknowledged revision ownership cannot be verified. Republish if needed.")
    successors = collector.revisions.filter(number__gt=number, acknowledged_at__isnull=False)
    if assignment_id is not None:
        successors = successors.filter(payload__assignment_id=str(assignment_id))
    superseded_at = successors.order_by("number").values_list("acknowledged_at", flat=True).first()
    points = {point["id"]: point for point in revision.payload["points"]}
    envelopes = list(
        _envelopes(
            rows,
            points,
            endpoint,
            timezone.now(),
            effective_at=revision.acknowledged_at,
            superseded_at=superseded_at,
        )
    )
    return TelemetryIngestionService.ingest(
        envelopes,
        endpoint.protocol,
        tenant_id=collector.site.organization.tenant.public_id,
        endpoint_id=endpoint.pk,
        expected_scope=revision.payload["ownership"],
    )


@transaction.atomic
def ingest_assignment_events(collector_id, token, assignment_id, *, number, events):
    """Route SNMP notifications the collector authenticated for an SNMP event assignment.

    Each event goes through the same commissioned-trap normalization as the in-process
    receiver (scope, stale publication, mapping and replay checks); the edge adds only the
    collector credential, assignment ownership, the edge.snmp.events entitlement and the
    current acknowledged revision. Receiver event IDs make resubmission idempotent.
    """
    from collectors.trap_receiver.commissioned import process_authenticated_trap

    collector = _authenticate(collector_id, token)
    current, endpoint = _current_configuration(collector, assignment_id, "ingestion")
    payload = current.payload
    if payload.get("protocol") != "SNMP_TRAP":
        raise ValueError("Events are accepted only for SNMP event assignments.")
    if current.number != number or current.acknowledged_at is None:
        raise ValueError("Submit events under the current acknowledged revision.")
    if not isinstance(events, list) or not 1 <= len(events) <= EVENT_LIMIT:
        raise ValueError(f"Submit 1 to {EVENT_LIMIT} events.")
    accepted = []
    for item in events:
        try:
            event = process_authenticated_trap(
                tenant_id=collector.site.organization.tenant.public_id,
                endpoint_id=endpoint.pk,
                receiver=payload["options"]["receiver"],
                authenticated_credential_id=UUID(payload["credential_ref"]),
                revision=payload["commissioning_checksum"],
                event_id=item["event_id"],
                source_ip=item["source_ip"],
                source_port=item["source_port"],
                enterprise_oid=item["enterprise_oid"],
                notification_oid=item["notification_oid"],
                varbinds=item["varbinds"],
                observed_at=item.get("observed_at"),
            )
        except WorkerScopeError as exc:
            raise PermissionDenied(str(exc)) from exc
        accepted.append(str(event.public_id))
    return {"accepted": len(accepted), "events": accepted}


@transaction.atomic
def ingest_assignment_groups(collector_id, token, *, batch_id, groups, admitted_tenant):
    collector = _authenticate(collector_id, token)
    if collector.site.organization.tenant.public_id != admitted_tenant:
        raise PermissionDenied("Collector tenant changed during admission.")
    if not 1 <= len(groups) <= 500:
        raise ValueError("A batch requires 1 to 500 assignment groups.")
    total = sum(len(group["observations"]) for group in groups)
    if not 1 <= total <= 500 or any(not group["observations"] for group in groups):
        raise ValueError("A batch requires 1 to 500 observations across nonempty groups.")
    normalized = [
        [str(group["assignment_id"]), group["revision"], group["observations"]] for group in groups
    ]
    if len({group[0] for group in normalized}) != len(normalized):
        raise ValueError("An assignment may appear only once in a batch.")
    canonical = json.dumps(
        ["edge.v2", normalized], sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    if len(canonical) > 512000:
        raise ValueError("Batch exceeds the size limit.")
    digest = _digest(canonical)
    receipt = collector.edgereceipt_set.filter(batch_id=batch_id).first()
    if receipt is not None:
        if receipt.payload_digest != digest:
            raise ValueError("Batch identifier was already used for different observations.")
        return receipt.acknowledgment
    acknowledgment = dict(
        batch_id=str(batch_id), accepted=total, inserted=0, duplicates=0, rejected=0
    )
    for assignment_id, number, rows in sorted(normalized, key=lambda group: group[0]):
        result = _ingest_revision(collector, number, rows, assignment_id)
        for key in ("inserted", "duplicates", "rejected"):
            acknowledgment[key] += getattr(result, key)
    EdgeReceipt.objects.create(
        collector=collector,
        batch_id=batch_id,
        payload_digest=digest,
        acknowledgment=acknowledgment,
    )
    return acknowledgment
