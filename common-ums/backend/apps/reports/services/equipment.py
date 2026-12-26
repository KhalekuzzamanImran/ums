"""Report sources for equipment performance, notification delivery and maintenance plans.

Each source reuses an existing calculation or domain service and re-authorizes
every source for the requesting (or scheduled execution) identity.
"""

from decimal import Decimal
from uuid import UUID

from apps.alerts.services.numeric_evaluation import ALERT_FEATURE
from apps.business.services.equipment_analytics import (
    consumption_intensity,
    equipment_energy_efficiency,
    equipment_periods,
    equipment_ratio_trend,
    equipment_runtime,
    equipment_runtime_trend,
)
from apps.business.services.indicators import _datetime, validate_period
from apps.capabilities.effective import feature_allows_device
from apps.configuration.models import EquipmentAsset
from apps.configuration.services.equipment import EQUIPMENT_FEATURE
from apps.maintenance.models import MaintenancePlan
from apps.maintenance.services.orders import authorize_asset
from apps.notifications.models import NotificationDelivery
from apps.notifications.services.reliable_delivery import delivery_ownership
from apps.notifications.services.routing import FEATURE as NOTIFICATION_FEATURE
from django.conf import settings
from django.core.exceptions import PermissionDenied

RUNTIME_HANDLER = "equipment.runtime_period.v1"
RATIO_HANDLER = "equipment.ratio_period.v1"
DELIVERY_HANDLER = "notifications.delivery_history.v1"
PLAN_HANDLER = "maintenance.plan_schedule.v1"
ROW_LIMIT = 500
RATIOS = {"intensity": consumption_intensity, "energy_efficiency": equipment_energy_efficiency}


def _actor(run):
    if not run.requested_by_id or run.trigger_type not in ("MANUAL", "SCHEDULED"):
        raise PermissionDenied
    return run.requested_by


def _text(parameters, key):
    value = parameters.get(key)
    if not isinstance(value, str) or not 1 <= len(value) <= 64:
        raise ValueError(f"Provide {key}.")
    return value


def _bucket(parameters):
    value = parameters.get("bucket_hours")
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("bucket_hours must be an integer.") from exc


def _asset(user, organization, parameters):
    if not (settings.EQUIPMENT_API_ENABLED and settings.UTILITY_ANALYTICS_API_ENABLED):
        raise PermissionDenied
    try:
        asset_id = UUID(parameters.get("asset"))
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("An equipment asset UUID is required.") from exc
    start, end = (_datetime(parameters.get(key)) for key in ("start", "end"))
    validate_period(start, end)
    asset = (
        EquipmentAsset.objects.filter(
            public_id=asset_id,
            is_active=True,
            device__organization=organization,
            device__is_active=True,
            system__is_active=True,
            template__is_active=True,
        )
        .select_related("device__site", "device__location", "template")
        .first()
    )
    if asset is None or not feature_allows_device(
        user, organization, asset.device, EQUIPMENT_FEATURE, "configuration.view_equipmentasset"
    ):
        raise PermissionDenied
    return asset, start, end


def _runtime(user, organization, parameters):
    asset, start, end = _asset(user, organization, parameters)
    role, bucket_hours = _text(parameters, "role"), _bucket(parameters)
    common = {"location": None, "role": role, "start": start, "end": end}
    if bucket_hours is None:
        return [equipment_runtime(user, organization, asset, **common)]
    return equipment_runtime_trend(user, organization, asset, **common, bucket_hours=bucket_hours)[
        "buckets"
    ]


def authorize_runtime_report(user, organization, parameters):
    return _runtime(user, organization, parameters)


def runtime_report_dataset(run):
    from apps.reports.services.core import ReportDataset

    rows = _runtime(_actor(run), run.organization, run.parameters)
    return ReportDataset(
        ("Start", "End", "Runtime seconds", "Availability percent", "Completeness"),
        tuple(
            (
                row["start"].isoformat(),
                row["end"].isoformat(),
                row["runtime_seconds"],
                row["availability_percent"],
                row["completeness"],
            )
            for row in rows
        ),
    )


def _ratio(user, organization, parameters):
    asset, start, end = _asset(user, organization, parameters)
    metric = parameters.get("metric")
    if metric not in RATIOS:
        raise ValueError("metric must be intensity or energy_efficiency.")
    consumption, production = (
        _text(parameters, "consumption_role"),
        _text(parameters, "production_role"),
    )
    if consumption == production:
        raise ValueError("Use distinct consumption and production roles.")
    bucket_hours = _bucket(parameters)
    if bucket_hours is not None:
        result = equipment_ratio_trend(
            user,
            organization,
            asset,
            location=None,
            consumption_role=consumption,
            production_role=production,
            start=start,
            end=end,
            bucket_hours=bucket_hours,
            efficiency=metric == "energy_efficiency",
        )
        return [
            {**bucket, "unit": result["unit"], "consumption": None, "production": None}
            for bucket in result["buckets"]
        ]
    periods = equipment_periods(
        user,
        organization,
        asset,
        location=None,
        inputs={consumption: "consumption", production: "production"},
        start=start,
        end=end,
    )
    result = RATIOS[metric](periods[consumption], periods[production])
    return [
        {
            **result,
            "start": start,
            "end": end,
            "consumption": periods[consumption]["quantity"],
            "production": periods[production]["quantity"],
        }
    ]


def authorize_ratio_report(user, organization, parameters):
    return _ratio(user, organization, parameters)


def ratio_report_dataset(run):
    from apps.reports.services.core import ReportDataset

    rows = _ratio(_actor(run), run.organization, run.parameters)
    return ReportDataset(
        ("Start", "End", "Value", "Unit", "Completeness", "Consumption", "Production"),
        tuple(
            (
                row["start"].isoformat(),
                row["end"].isoformat(),
                row["quantity"],
                row["unit"],
                row["completeness"],
                row["consumption"],
                row["production"],
            )
            for row in rows
        ),
    )


def _deliveries(user, organization, parameters):
    if not (settings.NOTIFICATION_API_ENABLED and settings.ALERT_API_ENABLED):
        raise PermissionDenied
    start, end = (_datetime(parameters.get(key)) for key in ("start", "end"))
    validate_period(start, end)
    rows = list(
        NotificationDelivery.objects.filter(
            delivery_ownership(),
            alert__organization=organization,
            scheduled_for__gte=start,
            scheduled_for__lt=end,
            alert__device__isnull=False,
        )
        .select_related("alert__device__site", "alert__device__location", "channel")
        .order_by("scheduled_for", "pk")[: ROW_LIMIT + 1]
    )
    if len(rows) > ROW_LIMIT:
        raise ValueError("Narrow the notification delivery period to at most 500 deliveries.")
    allowed = {}
    visible = []
    for row in rows:
        device = row.alert.device
        if device.pk not in allowed:
            allowed[device.pk] = feature_allows_device(
                user,
                organization,
                device,
                NOTIFICATION_FEATURE,
                "notifications.view_notificationdelivery",
            ) and feature_allows_device(
                user, organization, device, ALERT_FEATURE, "alerts.view_alertinstance"
            )
        if allowed[device.pk]:
            visible.append(row)
    return visible


def authorize_delivery_report(user, organization, parameters):
    return _deliveries(user, organization, parameters)


def delivery_report_dataset(run):
    from apps.reports.services.core import ReportDataset

    rows = _deliveries(_actor(run), run.organization, run.parameters)
    # Recipient addresses, subjects and bodies are personal content and are omitted.
    return ReportDataset(
        (
            "Scheduled",
            "Sent",
            "Channel",
            "Event",
            "Status",
            "Provider state",
            "Attempts",
            "Alert ID",
        ),
        tuple(
            (
                row.scheduled_for.isoformat(),
                row.sent_at.isoformat() if row.sent_at else "",
                row.channel.channel_type,
                row.event_type,
                row.status,
                row.provider_state,
                row.attempt_count,
                str(row.alert.public_id),
            )
            for row in rows
        ),
    )


def _plans(user, organization, parameters):
    if not settings.MAINTENANCE_API_ENABLED:
        raise PermissionDenied
    try:
        asset_id = UUID(parameters.get("asset"))
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("An equipment asset UUID is required.") from exc
    asset = EquipmentAsset.objects.filter(
        public_id=asset_id, device__organization=organization
    ).first()
    if asset is None:
        raise PermissionDenied
    authorize_asset(user, organization, asset, permission="maintenance.view_maintenanceplan")
    plans = list(
        MaintenancePlan.objects.filter(asset=asset, is_active=True).order_by("next_due_at", "pk")[
            : ROW_LIMIT + 1
        ]
    )
    if len(plans) > ROW_LIMIT:
        raise ValueError("The asset exceeds the bounded maintenance plan report.")
    return plans


def authorize_plan_report(user, organization, parameters):
    return _plans(user, organization, parameters)


def _runtime_progress(plan):
    if plan.trigger_type != "RUNTIME" or not plan.runtime_threshold:
        return None
    return str(Decimal(plan.runtime_accumulated) * 100 / Decimal(plan.runtime_threshold))


def plan_report_dataset(run):
    from apps.reports.services.core import ReportDataset

    plans = _plans(_actor(run), run.organization, run.parameters)
    return ReportDataset(
        (
            "Plan",
            "Title",
            "Trigger",
            "Interval days",
            "Next due",
            "Runtime threshold",
            "Runtime accumulated",
            "Runtime progress percent",
            "Last runtime observation",
        ),
        tuple(
            (
                plan.code,
                plan.title,
                plan.trigger_type,
                plan.interval_days,
                plan.next_due_at.isoformat(),
                plan.runtime_threshold,
                plan.runtime_accumulated if plan.trigger_type == "RUNTIME" else None,
                _runtime_progress(plan),
                plan.runtime_last_observed_at.isoformat() if plan.runtime_last_observed_at else "",
            )
            for plan in plans
        ),
    )


EQUIPMENT_REPORTS = {
    RUNTIME_HANDLER: (authorize_runtime_report, runtime_report_dataset),
    RATIO_HANDLER: (authorize_ratio_report, ratio_report_dataset),
    DELIVERY_HANDLER: (authorize_delivery_report, delivery_report_dataset),
    PLAN_HANDLER: (authorize_plan_report, plan_report_dataset),
}
