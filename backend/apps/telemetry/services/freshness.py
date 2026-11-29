from apps.capabilities.effective import BMS_TELEMETRY, feature_allows_device
from apps.metrics.models import DeviceModelMetric
from apps.telemetry.models import LatestNumericTelemetry, LatestStateTelemetry, QualityCode
from django.core.exceptions import PermissionDenied
from django.utils import timezone

FRESHNESS_STATUSES = ("MISSING", "FUTURE_TIMESTAMP", "INVALID_QUALITY", "STALE", "FRESH")
MODELS = {"NUMERIC": LatestNumericTelemetry, "STATE": LatestStateTelemetry}


def measurement_freshness(user, organization, device, metric_id, max_age_seconds):
    if type(max_age_seconds) is not int or not 1 <= max_age_seconds <= 604800:
        raise ValueError("Maximum age must be between 1 and 604,800 seconds.")
    measurement = (
        DeviceModelMetric.objects.filter(
            public_id=metric_id,
            device_model_id=device.device_model_id,
            is_active=True,
            metric__is_active=True,
        )
        .select_related("metric")
        .first()
    )
    if not measurement or measurement.metric.value_type not in MODELS:
        raise PermissionDenied
    model = MODELS[measurement.metric.value_type]
    if not feature_allows_device(
        user, organization, device, BMS_TELEMETRY, f"telemetry.view_{model._meta.model_name}"
    ):
        raise PermissionDenied

    latest = model.objects.filter(
        device=device,
        device_model_metric=measurement,
        observed_tenant_id=organization.tenant.public_id,
        observed_organization_id=organization.public_id,
        observed_site_id=device.site.public_id,
        observed_location_id=device.location.public_id if device.location_id else None,
    ).first()
    now = timezone.now()
    status, age = "MISSING", None
    if latest:
        seconds = (now - latest.observed_at).total_seconds()
        if seconds < 0:
            status = "FUTURE_TIMESTAMP"
        else:
            age = int(seconds)
            if latest.quality != QualityCode.GOOD:
                status = "INVALID_QUALITY"
            else:
                status = "STALE" if seconds > max_age_seconds else "FRESH"
    return {
        "device": device.public_id,
        "metric": measurement.public_id,
        "status": status,
        "age_seconds": age,
        "quality": latest.quality if latest else None,
        "source_protocol": latest.source_protocol if latest else None,
        "observed_at": latest.observed_at if latest else None,
        "evaluated_at": now,
    }
