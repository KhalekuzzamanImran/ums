from datetime import timedelta

from apps.alerts.models import MaintenanceScope, MaintenanceWindow
from apps.audit.services.writer import AuditWriter
from apps.capabilities.effective import effective_capabilities, feature_allows_device
from apps.configuration.models import EquipmentAsset
from apps.devices.protocol_setup import commissioning_scope
from apps.maintenance.models import (
    MaintenancePlan,
    WorkOrder,
    WorkOrderLog,
    WorkOrderStatus,
    WorkOrderTask,
)
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

FEATURE = "maintenance.work_orders"
ACTIVE = {WorkOrderStatus.OPEN, WorkOrderStatus.IN_PROGRESS}


class InvalidTransition(ValueError):
    pass


def asset_device(organization, asset):
    device = asset.device
    try:
        asset.clean()
    except ValidationError as exc:
        raise PermissionDenied from exc
    if (
        device.organization_id != organization.pk
        or not (
            asset.is_active
            and asset.system.is_active
            and asset.template.is_active
            and device.is_active
            and device.site.is_active
        )
        or (
            device.location_id
            and (not device.location.is_active or device.location.site_id != device.site_id)
        )
    ):
        raise PermissionDenied
    return device


def authorize_asset(user, organization, asset, *, site=None, location=None, permission):
    device = asset_device(organization, asset)
    if (
        (site and device.site_id != site.pk)
        or (location and device.location_id != location.pk)
        or not feature_allows_device(user, organization, device, FEATURE, permission)
    ):
        raise PermissionDenied
    return device


def _resolved_order(user, organization, order_id, *, site, location, write):
    orders = WorkOrder.objects
    if write:
        orders = orders.select_for_update(of=("self",))
    order = orders.select_related(
        "asset__device__site",
        "asset__device__location",
        "asset__system__site",
        "asset__template",
        "assignee",
        "maintenance_window",
    ).get(organization=organization, public_id=order_id)
    if order.scope != commissioning_scope(order.asset.device):
        raise PermissionDenied
    authorize_asset(
        user,
        organization,
        order.asset,
        site=site,
        location=location,
        permission="maintenance.view_workorder",
    )
    if write:
        authorize_asset(
            user,
            organization,
            order.asset,
            site=site,
            location=location,
            permission="maintenance.change_workorder",
        )
    return order


def _record(order, actor, action, detail=""):
    WorkOrderLog.objects.create(work_order=order, actor=actor, action=action, detail=detail)
    AuditWriter.write(
        category="MAINTENANCE",
        action=action,
        actor_user=actor,
        organization=order.organization,
        object_type="WorkOrder",
        object_id=str(order.public_id),
    )


@transaction.atomic
def create_corrective_order(
    user, organization, *, asset_id, title, priority, due_at, site, location
):
    asset = EquipmentAsset.objects.select_related(
        "device__site", "device__location", "system__site", "template"
    ).get(public_id=asset_id, device__organization=organization)
    authorize_asset(
        user,
        organization,
        asset,
        site=site,
        location=location,
        permission="maintenance.add_workorder",
    )
    order = WorkOrder.objects.create(
        organization=organization,
        asset=asset,
        scope=commissioning_scope(asset.device),
        title=title,
        due_at=due_at,
        priority=priority,
    )
    _record(order, user, "CREATE")
    return order


def read_work_order(user, organization, order_id, *, site, location):
    return _resolved_order(user, organization, order_id, site=site, location=location, write=False)


def _asset_measurement_devices(order, actor, site, location):
    devices = {order.asset.device_id: order.asset.device}
    for binding in order.asset.role_bindings.select_related(
        "device__site", "device__location", "measurement__metric__canonical_unit"
    ):
        try:
            binding.validate_for(order.asset)
        except ValidationError as exc:
            raise PermissionDenied from exc
        if (
            (site and binding.device.site_id != site.pk)
            or (location and binding.device.location_id != location.pk)
            or not feature_allows_device(
                actor, order.organization, binding.device, FEATURE, "maintenance.change_workorder"
            )
        ):
            raise PermissionDenied
        devices[binding.device_id] = binding.device
    return devices


def _assign_window(order, actor, start, end, site, location):
    if (
        order.maintenance_window_id is not None
        or start is None
        or end is None
        or not timedelta(0) < end - start <= timedelta(days=7)
        or end <= timezone.now()
    ):
        raise InvalidTransition("Specify a new maintenance window of up to seven days.")
    devices = _asset_measurement_devices(order, actor, site, location)
    window = MaintenanceWindow.objects.create(
        organization=order.organization,
        name=order.title,
        created_by=actor,
        starts_at=start,
        ends_at=end,
    )
    MaintenanceScope.objects.bulk_create(
        [
            MaintenanceScope(window=window, device=device, site=device.site)
            for device in devices.values()
        ]
    )
    order.maintenance_window = window
    order.save(update_fields=["maintenance_window", "updated_at"])


@transaction.atomic
def change_work_order(user, organization, order_id, *, site, location, action, note="", **values):
    order = _resolved_order(user, organization, order_id, site=site, location=location, write=True)
    if order.status not in ACTIVE:
        raise InvalidTransition("This work order is closed.")
    if action == "assign":
        assignee = get_user_model().objects.get(public_id=values.get("assignee"), is_active=True)
        authorize_asset(
            assignee, organization, order.asset, permission="maintenance.view_workorder"
        )
        authorize_asset(
            assignee, organization, order.asset, permission="maintenance.change_workorder"
        )
        order.assignee = assignee
        order.save(update_fields=["assignee", "updated_at"])
    elif action == "start" and order.status == WorkOrderStatus.OPEN and order.assignee_id:
        order.status = WorkOrderStatus.IN_PROGRESS
    elif action == "complete_task" and order.status == WorkOrderStatus.IN_PROGRESS:
        task = order.tasks.get(public_id=values.get("task"))
        if task.completed_at:
            return order
        task.completed_at, task.completed_by = timezone.now(), user
        task.save(update_fields=["completed_at", "completed_by", "updated_at"])
    elif action == "finish" and order.status == WorkOrderStatus.IN_PROGRESS:
        if not note or order.tasks.filter(completed_at__isnull=True).exists():
            raise InvalidTransition("Complete the checklist and record the resolution.")
        order.status = WorkOrderStatus.COMPLETED
    elif action == "cancel" and note:
        order.status = WorkOrderStatus.CANCELED
        if order.maintenance_window_id:
            MaintenanceWindow.objects.filter(
                pk=order.maintenance_window_id, organization=organization
            ).update(is_active=False, updated_at=timezone.now())
    elif action == "schedule_window":
        _assign_window(order, user, values.get("start"), values.get("end"), site, location)
    elif action != "log" or not note:
        raise InvalidTransition("The requested work order action is unavailable.")
    order.save(update_fields=["status", "updated_at"])
    _record(order, user, action.upper(), note)
    return order


@transaction.atomic
def schedule_due_plan(tenant_id, plan_id, *, now=None):
    now = now or timezone.now()
    plan = (
        MaintenancePlan.objects.select_for_update(of=("self",))
        .select_related(
            "asset__system__site",
            "asset__template",
            "asset__device__organization__tenant",
            "asset__device__site",
            "asset__device__location",
        )
        .get(
            public_id=plan_id,
            is_active=True,
            asset__device__organization__tenant__public_id=tenant_id,
            asset__device__organization__is_active=True,
            asset__device__organization__tenant__status="ACTIVE",
        )
    )
    organization = plan.asset.device.organization
    asset_device(organization, plan.asset)
    if FEATURE not in effective_capabilities(organization.tenant).features:
        raise PermissionDenied
    plan.clean()
    if plan.next_due_at > now:
        return None
    order, created = WorkOrder.objects.get_or_create(
        plan=plan,
        due_at=plan.next_due_at,
        defaults={
            "asset": plan.asset,
            "organization": organization,
            "title": plan.title,
            "scope": commissioning_scope(plan.asset.device),
        },
    )
    if created:
        WorkOrderTask.objects.bulk_create(
            [
                WorkOrderTask(work_order=order, number=index, label=label)
                for index, label in enumerate(plan.checklist, 1)
            ]
        )
        _record(order, None, "SCHEDULE")
    plan.next_due_at += timedelta(days=plan.interval_days)
    plan.save(update_fields=["next_due_at", "updated_at"])
    return order
