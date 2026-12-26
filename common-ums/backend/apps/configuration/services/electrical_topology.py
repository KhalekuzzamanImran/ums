"""Configured electrical topology per site (UI-13).

The topology is declared, validated and stored per site. It is a directed acyclic graph:
each connection delivers power from ``upstream`` to ``downstream``. Readings and operating
states are read only from each node's configured measurements, through the BMS telemetry
read path (feature, license, grant, scope and observation provenance). A missing,
unreadable or non-GOOD value yields ``null`` or ``unknown`` with an explicit status. No
state or flow is inferred from other meters, and no site's layout is built into the code.
"""

import re
from graphlib import CycleError, TopologicalSorter

from apps.audit.services.writer import AuditWriter
from apps.capabilities.effective import BMS_TELEMETRY, feature_allows_device
from apps.configuration.models import ElectricalConnection, ElectricalNode, ElectricalNodeKind
from apps.devices.models import Device
from apps.metrics.models import DeviceModelMetric
from apps.organizations.models import Location, Site
from apps.organizations.services.access import PermissionService, ResourceScope
from apps.telemetry.services.bms_read import read_bms
from apps.tenancy.models import TenantMembership
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

VIEW_PERMISSION = "configuration.view_electricalnode"
NODE_LIMIT = 200
CONNECTION_LIMIT = 400
STATE_VALUE_LIMIT = 20
CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
SOURCES = {ElectricalNodeKind.GRID, ElectricalNodeKind.GENERATOR, ElectricalNodeKind.SOLAR}
NODE_KEYS = {
    "code",
    "name",
    "kind",
    "location",
    "device",
    "power_metric",
    "state_metric",
    "energized_values",
    "de_energized_values",
    "order",
}


def _state_values(node, key):
    values = node.get(key, [])
    if (
        not isinstance(values, list)
        or len(values) > STATE_VALUE_LIMIT
        or not all(isinstance(value, str) and 0 < len(value) <= 100 for value in values)
    ):
        raise ValueError(f"Node {node['code']}: {key} must be up to 20 short strings.")
    return values


def _measurement(device, public_id, value_type, label, code):
    if public_id is None:
        return None
    if device is None:
        raise ValueError(f"Node {code}: a {label} measurement needs a device.")
    metric = DeviceModelMetric.objects.filter(
        public_id=public_id,
        device_model_id=device.device_model_id,
        is_active=True,
        metric__is_active=True,
        metric__value_type=value_type,
    ).first()
    if metric is None:
        raise ValueError(
            f"Node {code}: the {label} measurement must be an active {value_type} "
            "measurement of the device's model."
        )
    return metric


def validate_topology(site, document):
    """Return validated node and connection rows, or raise ValueError with the first problem."""
    if not isinstance(document, dict) or document.keys() - {"nodes", "connections"}:
        raise ValueError("A topology declares only nodes and connections.")
    nodes, connections = document.get("nodes", []), document.get("connections", [])
    if not isinstance(nodes, list) or not isinstance(connections, list):
        raise ValueError("Nodes and connections must be lists.")
    if len(nodes) > NODE_LIMIT or len(connections) > CONNECTION_LIMIT:
        raise ValueError("A topology has at most 200 nodes and 400 connections.")
    rows = {}
    for node in nodes:
        if (
            not isinstance(node, dict)
            or node.keys() - NODE_KEYS
            or not {"code", "name", "kind"} <= node.keys()
        ):
            raise ValueError("Each node needs code, name and kind, and only declared fields.")
        code = node["code"]
        if not isinstance(code, str) or not CODE.match(code) or code in rows:
            raise ValueError(f"Node code {code!r} is invalid or repeated.")
        if not isinstance(node["name"], str) or not 0 < len(node["name"].strip()) <= 180:
            raise ValueError(f"Node {code}: name must be 1-180 characters.")
        if node["kind"] not in ElectricalNodeKind.values:
            raise ValueError(f"Node {code}: unsupported kind {node['kind']!r}.")
        location = None
        if node.get("location") is not None:
            location = Location.objects.filter(
                public_id=node["location"], site=site, is_active=True
            ).first()
            if location is None:
                raise ValueError(
                    f"Node {code}: the location must be an active location of the site."
                )
        device = None
        if node.get("device") is not None:
            device = Device.objects.filter(
                public_id=node["device"], site=site, organization=site.organization, is_active=True
            ).first()
            if device is None:
                raise ValueError(f"Node {code}: the device must be an active device of the site.")
        power = _measurement(device, node.get("power_metric"), "NUMERIC", "power", code)
        state = _measurement(device, node.get("state_metric"), "STATE", "state", code)
        energized = _state_values(node, "energized_values")
        de_energized = _state_values(node, "de_energized_values")
        if set(energized) & set(de_energized):
            raise ValueError(
                f"Node {code}: a state value cannot be both energized and de-energized."
            )
        if (energized or de_energized) and state is None:
            raise ValueError(f"Node {code}: state values need a state measurement.")
        if state is not None and not energized:
            raise ValueError(f"Node {code}: a state measurement needs its energized values.")
        order = node.get("order", 0)
        if not isinstance(order, int) or isinstance(order, bool) or not 0 <= order <= 10000:
            raise ValueError(f"Node {code}: order must be an integer from 0 to 10000.")
        rows[code] = {
            "name": node["name"].strip(),
            "kind": node["kind"],
            "location": location,
            "device": device,
            "power_metric": power,
            "state_metric": state,
            "energized_values": energized,
            "de_energized_values": de_energized,
            "display_order": order,
        }
    pairs = []
    graph = {code: set() for code in rows}
    for connection in connections:
        if not isinstance(connection, dict) or connection.keys() != {"upstream", "downstream"}:
            raise ValueError("Each connection declares exactly upstream and downstream.")
        upstream, downstream = connection["upstream"], connection["downstream"]
        if upstream not in rows or downstream not in rows:
            raise ValueError(f"Connection {upstream!r} -> {downstream!r} names an undeclared node.")
        if upstream == downstream or (upstream, downstream) in pairs:
            raise ValueError(f"Connection {upstream} -> {downstream} is a loop or repeated.")
        if rows[downstream]["kind"] in SOURCES:
            raise ValueError(f"Connection {upstream} -> {downstream}: a source has no upstream.")
        pairs.append((upstream, downstream))
        graph[downstream].add(upstream)
    try:
        tuple(TopologicalSorter(graph).static_order())
    except CycleError as exc:
        raise ValueError("Connections must not form a cycle.") from exc
    return rows, pairs


@transaction.atomic
def configure_topology(site_id, document, *, actor):
    """Replace a site's topology. Removed elements are deactivated, never deleted."""
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied
    site = (
        Site.objects.select_for_update()
        .select_related("organization")
        .get(public_id=site_id, is_active=True, organization__is_active=True)
    )
    rows, pairs = validate_topology(site, document)
    existing = {node.code: node for node in ElectricalNode.objects.filter(site=site)}
    nodes = {}
    for code, values in rows.items():
        node = existing.get(code) or ElectricalNode(site=site, code=code)
        for field, value in values.items():
            setattr(node, field, value)
        node.is_active = True
        node.save()
        nodes[code] = node
    ElectricalNode.objects.filter(site=site, is_active=True).exclude(code__in=rows).update(
        is_active=False
    )
    wanted = {(nodes[up].pk, nodes[down].pk) for up, down in pairs}
    current = {
        (row.upstream_id, row.downstream_id): row
        for row in ElectricalConnection.objects.filter(site=site)
    }
    for key, row in current.items():
        active = key in wanted
        if row.is_active != active:
            row.is_active = active
            row.save(update_fields=["is_active", "updated_at"])
    for upstream, downstream in wanted - current.keys():
        ElectricalConnection.objects.create(
            site=site, upstream_id=upstream, downstream_id=downstream
        )
    AuditWriter.write(
        category="CONFIGURATION",
        action="ELECTRICAL_TOPOLOGY",
        actor_user=actor,
        organization=site.organization,
        object_type="Site",
        object_id=str(site.public_id),
    )
    return {"nodes": len(nodes), "connections": len(wanted)}


def may_view_topology(user, organization, site):
    if not (
        user.is_authenticated
        and user.is_active
        and TenantMembership.objects.current(timezone.now())
        .filter(user=user, tenant_id=organization.tenant_id)
        .exists()
    ):
        return False
    scope = ResourceScope.from_grants(
        PermissionService.grants(user, organization, VIEW_PERMISSION, site=site), organization
    )
    return scope.permits(site=site.pk, location=None)


def _latest(user, organization, node, metric):
    """One configured measurement's latest value, with an explicit status."""
    if metric is None:
        return None, "NOT_CONFIGURED"
    # The latest-value grant for this measurement's own type; read_bms re-checks it.
    permission = (
        "telemetry.view_latestnumerictelemetry"
        if metric.metric.value_type == "NUMERIC"
        else "telemetry.view_lateststatetelemetry"
    )
    if not feature_allows_device(user, organization, node.device, BMS_TELEMETRY, permission):
        return None, "NOT_AUTHORIZED"
    try:
        rows = read_bms(
            user, organization, node.device, series="latest", metric_id=metric.public_id, limit=1
        )
    except PermissionDenied:
        return None, "NOT_AUTHORIZED"
    if not rows["results"]:
        return None, "NO_DATA"
    row = rows["results"][0]
    return row, "OK" if row["quality"] == "GOOD" else "NOT_GOOD_QUALITY"


def read_topology(user, organization, site):
    if not may_view_topology(user, organization, site):
        raise PermissionDenied
    nodes = list(
        ElectricalNode.objects.filter(site=site, is_active=True)
        .select_related(
            "location",
            "device__site",
            "device__location",
            "power_metric__metric",
            "state_metric__metric",
        )
        .order_by("display_order", "code")
    )
    output = []
    for node in nodes:
        reading, reading_status = _latest(user, organization, node, node.power_metric)
        state_row, state_status = _latest(user, organization, node, node.state_metric)
        state = "unknown"
        if state_status == "OK":
            if state_row["value"] in node.energized_values:
                state = "energized"
            elif state_row["value"] in node.de_energized_values:
                state = "de_energized"
            else:
                state_status = "UNMAPPED_VALUE"
        output.append(
            {
                "id": node.public_id,
                "code": node.code,
                "name": node.name,
                "kind": node.kind,
                "location": node.location.public_id if node.location_id else None,
                "device": node.device.public_id if node.device_id else None,
                "state": state,
                "state_status": state_status,
                "state_observed_at": state_row["observed_at"] if state_row else None,
                "reading": {
                    "value": reading["value"] if reading_status == "OK" else None,
                    "unit": reading["unit"] if reading else None,
                    "observed_at": reading["observed_at"] if reading else None,
                    "status": reading_status,
                },
            }
        )
    connections = ElectricalConnection.objects.filter(
        site=site, is_active=True, upstream__is_active=True, downstream__is_active=True
    ).select_related("upstream", "downstream")
    return {
        "site": {"id": site.public_id, "code": site.code, "name": site.name},
        "configured": bool(output),
        "nodes": output,
        "connections": [
            {
                "id": row.public_id,
                "upstream": row.upstream.public_id,
                "downstream": row.downstream.public_id,
            }
            for row in connections.order_by(
                "upstream__display_order", "upstream__code", "downstream__code"
            )
        ],
    }
