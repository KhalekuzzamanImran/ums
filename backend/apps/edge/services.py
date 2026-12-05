import hashlib
import hmac
import json
import re
import secrets
from datetime import UTC, timedelta
from math import isfinite
from uuid import UUID

from apps.audit.services.writer import AuditWriter
from apps.capabilities.effective import BMS_EDGE, effective_capabilities
from apps.capabilities.services import tenant_capabilities
from apps.devices.models import BacnetController
from apps.edge.models import EdgeAssignment, EdgeCollector, EdgeReceipt, EdgeRevision
from apps.licensing.entitlements import evaluate_license
from apps.organizations.models import Site
from apps.telemetry.envelopes import TelemetryEnvelope
from apps.telemetry.models import QualityCode
from apps.telemetry.services.ingestion import TelemetryIngestionService
from apps.tenancy.models import Tenant
from apps.tenancy.worker_scope import device_relationships, scoped_organizations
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
    site = Site.objects.get(
        scoped_organizations("organization"),
        organization__tenant=tenant,
        public_id=site_id,
        is_active=True,
    )
    enabled = effective_capabilities(tenant)
    if (
        BMS_EDGE not in enabled.features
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
    token = None if revoke else secrets.token_urlsafe(32)
    collector.token_digest = _digest(token) if token else ""
    collector.is_active = not revoke
    collector.save(update_fields=["token_digest", "is_active", "updated_at"])
    if revoke:
        collector.assignments.filter(is_active=True).update(is_active=False)
    _audit(actor, collector, "REVOKE" if revoke else "ROTATE")
    return token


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
    if BMS_EDGE not in enabled.features or (
        assignment is None
        and assignments.values("controller__endpoint__device_id").distinct().count()
        >= enabled.device_capacity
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


def _current_configuration(collector, assignment_id=None):
    tenant = collector.site.organization.tenant
    if BMS_EDGE not in tenant_capabilities(tenant)[1]:
        raise PermissionDenied("Tenant disabled BACnet edge collection.")
    # A verified current license can remove access immediately. Existing collection
    # during license continuity states stays subject to the pending vendor policy.
    if (
        evaluate_license(tenant).license is not None
        and BMS_EDGE not in effective_capabilities(tenant).features
    ):
        raise PermissionDenied("The current license does not permit BACnet edge collection.")
    revisions = collector.revisions.all()
    if assignment_id is not None:
        revisions = revisions.filter(payload__assignment_id=str(assignment_id), payload__version=2)
    else:
        revisions = revisions.filter(payload__version=1)
    revision = revisions.order_by("-number").first()
    if revision is None:
        raise ValueError("No published configuration.")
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
def assignment_configuration(collector_id, token, assignment_id):
    revision, _ = _current_configuration(_authenticate(collector_id, token), assignment_id)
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


def _envelopes(rows, points, controller, now, *, effective_at, superseded_at):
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
            device_id=controller.endpoint.device_id,
            device_model_metric_id=point["metric_id"],
            observed_at=observed.astimezone(UTC),
            quality=quality,
            source_protocol="BACNET_IP",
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
    current_revision, controller = _current_configuration(collector, assignment_id)
    revision = collector.revisions.filter(number=number, acknowledged_at__isnull=False).first()
    if (
        revision is None
        or revision.payload.get("ownership")
        != _snapshot_scope(collector, controller.endpoint.device)
        or revision.payload["controller_id"] != current_revision.payload["controller_id"]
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
            controller,
            timezone.now(),
            effective_at=revision.acknowledged_at,
            superseded_at=superseded_at,
        )
    )
    return TelemetryIngestionService.ingest(
        envelopes,
        "BACNET_IP",
        tenant_id=collector.site.organization.tenant.public_id,
        endpoint_id=controller.endpoint_id,
        expected_scope=revision.payload["ownership"],
    )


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
