from apps.capabilities.effective import feature_allows_device
from apps.configuration.models import CollectionConfigurationRevision, DeviceCollectionAssignment
from apps.configuration.services.equipment import EQUIPMENT_FEATURE
from apps.configuration.services.resolver import CollectionConfigurationService
from apps.devices.models import BacnetPoint, DeviceEndpoint
from apps.edge.models import EdgeAssignment, EdgeRevision
from apps.metrics.models import ModbusMetricMapping, SnmpMetricMapping
from apps.scheduler.models import CollectionSchedule
from apps.tenancy.worker_scope import endpoint_relationships
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q

BLOCKING_STATES = frozenset(
    {
        "UNBOUND",
        "INVALID_BINDING",
        "INVALID_PROFILE",
        "EDGE_UNACKNOWLEDGED",
        "POLLING_NOT_READY",
        "COLLECTION_UNCONFIGURED",
    }
)


def measurement_collection_state(device, measurement):
    """Return how the measurement is configured for collection, without user scope checks."""
    return _measurement_collection(device, measurement)


def _measurement_collection(device, measurement):
    endpoints = DeviceEndpoint.objects.filter(
        endpoint_relationships(""), device=device, is_active=True
    )
    point = BacnetPoint.objects.filter(
        Q(location__isnull=True) | Q(location_id=device.location_id),
        controller__endpoint__in=endpoints.filter(protocol="BACNET_IP"),
        metric=measurement,
        is_active=True,
    )
    assignment = EdgeAssignment.objects.filter(
        controller_id__in=point.values("controller_id"),
        collector__site_id=device.site_id,
        collector__is_active=True,
        is_active=True,
    ).first()
    if assignment:
        acknowledged = (
            EdgeRevision.objects.filter(
                collector_id=assignment.collector_id, acknowledged_at__isnull=False
            )
            .order_by("-number")
            .first()
        )
        return (
            "EDGE_ACKNOWLEDGED"
            if acknowledged
            and _contains_edge_role(acknowledged.payload, assignment, device, measurement)
            else "EDGE_UNACKNOWLEDGED"
        )

    collection = (
        DeviceCollectionAssignment.objects.filter(device=device).select_related("profile").first()
    )
    if collection is not None and (
        not collection.profile.is_active
        or collection.profile.organization_id not in (None, device.organization_id)
        or collection.profile.device_type_id not in (None, device.device_model.device_type_id)
    ):
        return "INVALID_PROFILE"
    if collection and collection.is_active:
        schedule = (
            CollectionSchedule.objects.filter(
                device=device,
                endpoint__in=endpoints.filter(protocol__in=("SNMP", "MODBUS_TCP")),
                is_active=True,
                configuration_revision__device=device,
            )
            .select_related("configuration_revision")
            .first()
        )
        expected = CollectionConfigurationService.resolve(collection)
        if (
            schedule
            and schedule.configuration_revision.snapshot == expected
            and measurement.pk in expected["metric_ids"]
            and schedule.interval_seconds == expected["interval_seconds"]
            and schedule.timeout_seconds == expected["timeout_seconds"]
            and schedule.retry_count == expected["retry_count"]
            and _has_poll_mapping(schedule.endpoint, measurement)
        ):
            return "POLLING_CONFIGURED"
        return "POLLING_NOT_READY"
    published = (
        CollectionConfigurationRevision.objects.filter(
            device=device, snapshot__purpose="commissioning"
        )
        .order_by("-revision")
        .first()
    )
    if (
        published
        and any(
            entry["measurement"] == str(measurement.public_id)
            for entry in published.snapshot["mappings"]
        )
        and device.endpoints.filter(
            public_id=published.snapshot["endpoint"],
            protocol=published.snapshot["protocol"],
        ).exists()
    ):
        return "COMMISSIONING_PUBLISHED"
    return "COLLECTION_UNCONFIGURED"


def _has_poll_mapping(endpoint, measurement):
    if endpoint.protocol == "SNMP":
        return (
            hasattr(endpoint, "snmp_config")
            and SnmpMetricMapping.objects.filter(
                device_model_metric=measurement, is_active=True
            ).exists()
        )
    return (
        hasattr(endpoint, "modbus_config")
        and ModbusMetricMapping.objects.filter(
            device_model_metric=measurement, is_active=True
        ).exists()
    )


def _contains_edge_role(payload, assignment, device, measurement):
    scope = payload.get("ownership", {})
    return (
        payload.get("assignment_id") == str(assignment.public_id)
        and scope.get("tenant") == str(device.organization.tenant.public_id)
        and scope.get("organization") == str(device.organization.public_id)
        and scope.get("site") == str(device.site.public_id)
        and scope.get("device") == str(device.public_id)
        and scope.get("location")
        == (str(device.location.public_id) if device.location_id else None)
        and any(point.get("metric_id") == measurement.pk for point in payload.get("points", []))
    )


def authorize_readiness(user, organization, asset, *, location):
    """Return the asset's role bindings when every bound device is visible to the user."""
    bindings = {
        binding.role: binding
        for binding in asset.role_bindings.select_related(
            "device__site",
            "device__location",
            "device__device_model",
            "measurement__metric__canonical_unit",
        )
    }
    for binding in bindings.values():
        device = binding.device
        if (location and device.location_id != location.pk) or not feature_allows_device(
            user, organization, device, EQUIPMENT_FEATURE, "configuration.view_equipmentasset"
        ):
            raise PermissionDenied
    return bindings


def equipment_readiness(user, organization, asset, *, location):
    bindings = authorize_readiness(user, organization, asset, location=location)
    roles = []
    for role, declaration in sorted(asset.template.measurement_roles.items()):
        binding = bindings.get(role)
        if binding is None:
            state = "UNBOUND"
        else:
            try:
                binding.validate_for(asset)
            except ValidationError:
                state = "INVALID_BINDING"
            else:
                state = _measurement_collection(binding.device, binding.measurement)
        roles.append({"role": role, "required": declaration["required"], "state": state})
    blocking = BLOCKING_STATES
    required = [role for role in roles if role["required"]]
    return {
        "asset": asset.public_id,
        "configured": bool(required) and all(role["state"] not in blocking for role in required),
        "roles": roles,
    }
