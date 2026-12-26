from datetime import timedelta
from uuid import UUID

from apps.alerts.models import AlertInstance, AlertSeverity, AlertStatus
from apps.alerts.services.numeric_evaluation import ALERT_FEATURE
from apps.capabilities.effective import effective_capabilities
from apps.configuration.models import EquipmentAsset, UtilitySystem
from apps.devices.models import Device
from apps.maintenance.models import WorkOrder, WorkOrderStatus
from apps.maintenance.services.orders import FEATURE as MAINTENANCE_FEATURE
from apps.notifications.services.routing import FEATURE as NOTIFICATION_FEATURE
from apps.organizations.models import Location, Site
from apps.organizations.services.access import PermissionService, ResourceScope
from apps.tenancy.models import TenantMembership
from django.core.exceptions import PermissionDenied
from django.db.models import F, OuterRef, Q, Subquery, TextField
from django.db.models.functions import Cast, JSONObject
from django.utils import timezone

RESOURCE_FIELDS = {
    "site": (Site, "organization"),
    "location": (Location, "site__organization"),
    "equipment": (EquipmentAsset, "device__organization"),
    "utility_system": (UtilitySystem, "site__organization"),
}


def validate_query(org, filters, *, orders, inbox, trend=False):
    enum_fields = {"status": WorkOrderStatus.values if orders else AlertStatus.values}
    if orders:
        enum_fields["due"] = ("overdue", "upcoming")
    else:
        enum_fields["severity"] = AlertSeverity.values
        enum_fields["acknowledgment"] = ("acknowledged", "unacknowledged")
    if inbox:
        enum_fields["recipient"] = ("self",)
        enum_fields["delivery_state"] = ("SENT",)
    allowed = RESOURCE_FIELDS.keys() | enum_fields.keys() | {"lookback_hours"}
    if trend:
        allowed |= {"bucket_hours"}
    if not isinstance(filters, dict) or filters.keys() - allowed:
        raise ValueError("Unsupported operational widget filter.")
    hours = filters.get("lookback_hours")
    if type(hours) is not int or not 1 <= hours <= 744:
        raise ValueError("Use a lookback of 1 to 744 hours.")
    if trend:
        bucket = filters.get("bucket_hours")
        if (
            type(bucket) is not int
            or bucket < 1
            or hours % bucket
            or not 1 <= hours // bucket <= 62
        ):
            raise ValueError("Trend buckets must divide the lookback into 1 to 62 buckets.")
    for key, choices in enum_fields.items():
        if key in filters and filters[key] not in choices:
            raise ValueError(f"Unsupported operational filter value for {key}.")
    for key, (model, owner_path) in RESOURCE_FIELDS.items():
        if key not in filters:
            continue
        value = filters[key]
        if (
            not isinstance(value, str)
            or str(UUID(value)) != value
            or not model.objects.filter(
                **{owner_path: org}, public_id=value, is_active=True
            ).exists()
        ):
            raise ValueError(f"Operational filter {key} is unavailable in this organization.")


def _authorized_devices(request, filters, *, feature, permission, inbox):
    organization = request.organization
    if (
        not TenantMembership.objects.current(timezone.now())
        .filter(user=request.user, tenant=organization.tenant)
        .exists()
    ):
        raise PermissionDenied
    features = effective_capabilities(organization.tenant, read_only=True).features
    needed = {feature, NOTIFICATION_FEATURE} if inbox else {feature}
    if not needed <= features.keys():
        raise PermissionDenied
    predicates = Q()
    for code in needed:
        for action in {*features[code], permission}:
            grants = PermissionService.grants(request.user, organization, action)
            scope = ResourceScope.from_grants(grants, organization)
            if not (scope.organization_wide or scope.sites or scope.locations):
                raise PermissionDenied
            if not scope.organization_wide:
                predicates &= Q(site_id__in=scope.sites) | Q(location_id__in=scope.locations)
    devices = Device.objects.filter(
        predicates,
        Q(location__isnull=True) | Q(location__site_id=F("site_id"), location__is_active=True),
        organization=organization,
        is_active=True,
        site__organization=organization,
        site__is_active=True,
    )
    constrained = False
    for field in ("site", "location"):
        context = getattr(request, f"{field}_context")
        if context is not None:
            devices = devices.filter(**{field: context})
            constrained = True
        if field in filters:
            devices = devices.filter(**{f"{field}__public_id": filters[field]})
            constrained = True
    for field, path in (
        ("equipment", "equipment_asset"),
        ("utility_system", "equipment_asset__system"),
    ):
        if field in filters:
            devices = devices.filter(
                **{f"{path}__public_id": filters[field], f"{path}__is_active": True}
            )
            constrained = True
    if constrained and not devices.exists():
        raise PermissionDenied
    return devices


def authorized_operation_rows(request, filters, *, orders, inbox, schemes):
    org = request.organization
    model = WorkOrder if orders else AlertInstance
    device_path = "asset__device" if orders else "device"
    now = timezone.now()
    devices = _authorized_devices(
        request,
        filters,
        feature=MAINTENANCE_FEATURE if orders else ALERT_FEATURE,
        permission="maintenance.view_workorder" if orders else "alerts.view_alertinstance",
        inbox=inbox,
    )
    time_field = "created_at" if orders else "last_triggered_at"
    rows = model.objects.filter(
        organization=org,
        **{
            f"{device_path}_id__in": devices.values("pk"),
            f"{time_field}__gte": now - timedelta(hours=filters["lookback_hours"]),
            f"{time_field}__lte": now,
        },
    )
    if orders:
        rows = rows.filter(
            asset__is_active=True,
            asset__system__is_active=True,
            asset__template__is_active=True,
            asset__system__site_id=F("asset__device__site_id"),
            asset__template__device_model_id=F("asset__device__device_model_id"),
        ).filter(
            Q(asset__system__location__isnull=True)
            | Q(asset__system__location_id=F("asset__device__location_id")),
            scope=_source_snapshot(device_path, orders=True),
        )
    else:
        rows = rows.filter(
            context__evaluator__in=schemes,
            context__ownership=_source_snapshot(device_path, orders=False),
            rule__organization=org,
            site_id=F("device__site_id"),
        )
    for field in ("status", "severity"):
        if field in filters:
            rows = rows.filter(**{field: filters[field]})
    if "acknowledgment" in filters:
        rows = rows.filter(acknowledged_at__isnull=filters["acknowledgment"] == "unacknowledged")
    if "due" in filters:
        lookup = "due_at__lt" if filters["due"] == "overdue" else "due_at__gte"
        rows = rows.filter(**{lookup: now})
    return rows


def _source_snapshot(path, *, orders):
    # Match the persisted provenance exactly, including a null location.
    fields = {
        "tenant": "organization__tenant__public_id",
        "organization": "organization__public_id",
        "site": "site__public_id",
    }
    if orders:
        fields["device"] = "public_id"
    else:
        fields = {f"observed_{key}_id": value for key, value in fields.items()}
    snapshot = {key: Cast(f"{path}__{value}", TextField()) for key, value in fields.items()}
    # An inner join in the equality predicate would drop devices without a location.
    location = Location.objects.filter(pk=OuterRef(f"{path}__location_id")).values("public_id")
    snapshot["location" if orders else "observed_location_id"] = Cast(
        Subquery(location[:1]), TextField()
    )
    return JSONObject(**snapshot)
