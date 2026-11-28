from datetime import timedelta

from apps.capabilities.effective import BMS_TELEMETRY, feature_allows_device
from apps.telemetry.models import (
    LatestNumericTelemetry,
    LatestStateTelemetry,
    NumericTelemetry,
    StateTelemetry,
)
from django.core.exceptions import PermissionDenied
from django.utils import timezone


def read_bms(
    user, organization, device, *, series="latest", metric_id=None, start=None, end=None, limit=100
):
    if series not in {"latest", "history"} or not 1 <= limit <= 500:
        raise ValueError("Unsupported or unbounded telemetry query.")
    if series == "history" and (
        metric_id is None
        or not start
        or not end
        or timezone.is_naive(start)
        or timezone.is_naive(end)
        or not timedelta(0) < end - start <= timedelta(days=31)
    ):
        raise ValueError("History requires a metric and an aware interval up to 31 days.")
    models = (
        (LatestNumericTelemetry, LatestStateTelemetry)
        if series == "latest"
        else (NumericTelemetry, StateTelemetry)
    )
    combined = []
    authorized = False
    for model in models:
        if not feature_allows_device(
            user,
            organization,
            device,
            BMS_TELEMETRY,
            f"telemetry.view_{model._meta.model_name}",
        ):
            continue
        authorized = True
        rows = model.objects.filter(
            device=device,
            source_protocol="BACNET_IP",
            observed_tenant_id=organization.tenant.public_id,
            observed_organization_id=organization.public_id,
            observed_site_id=device.site.public_id,
            observed_location_id=device.location.public_id if device.location_id else None,
            device_model_metric__device_model_id=device.device_model_id,
            device_model_metric__is_active=True,
            device_model_metric__metric__is_active=True,
        )
        if metric_id is not None:
            rows = rows.filter(device_model_metric__public_id=metric_id)
        if series == "history":
            rows = rows.filter(observed_at__gte=start, observed_at__lt=end)
        for row in rows.select_related("device_model_metric__metric__canonical_unit").order_by(
            "-observed_at", "-pk"
        )[: limit + 1]:
            metric = row.device_model_metric.metric
            combined.append(
                (
                    row.observed_at,
                    model._meta.model_name,
                    row.pk,
                    {
                        "metric": row.device_model_metric.public_id,
                        "value": row.value,
                        "observed_at": row.observed_at,
                        "quality": row.quality,
                        "unit": metric.canonical_unit.symbol if metric.canonical_unit else None,
                        "age_seconds": max(
                            0, int((timezone.now() - row.observed_at).total_seconds())
                        ),
                    },
                )
            )
    if not authorized:
        raise PermissionDenied
    combined.sort(key=lambda row: row[:3], reverse=True)
    return {"results": [row[3] for row in combined[:limit]], "truncated": len(combined) > limit}
