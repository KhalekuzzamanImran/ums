from apps.telemetry.models import NumericTelemetry
from django.db.models import Avg, Max, Min


class TelemetryQueryService:
    @staticmethod
    def numeric_summary(device_id, metric_id, start, end):
        qs = NumericTelemetry.objects.filter(
            device_id=device_id,
            device_model_metric_id=metric_id,
            observed_at__gte=start,
            observed_at__lt=end,
        ).order_by("observed_at")
        first = qs.first()
        last = qs.last()
        agg = qs.aggregate(min=Min("value"), max=Max("value"), avg=Avg("value"))
        return {
            "first": None if first is None else first.value,
            "last": None if last is None else last.value,
            "count": qs.count(),
            **agg,
        }
