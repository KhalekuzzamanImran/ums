from apps.metrics.models import MetricValueType, SnmpMetricMapping
from apps.telemetry.envelopes import TelemetryEnvelope
from collectors.common.base import (
    CollectorConfigurationError,
    CollectorResult,
    MetricCollectionError,
    ProtocolAdapter,
)
from collectors.snmp.client import SnmpClient
from collectors.snmp.decoder import SnmpValueDecoder
from django.utils import timezone


class SnmpAdapter(ProtocolAdapter):
    protocol_code = "SNMP"
    client_class = SnmpClient

    def execute(self, context):
        try:
            config = context.endpoint.snmp_config
        except Exception as exc:
            raise CollectorConfigurationError("SNMP endpoint configuration is missing") from exc
        secret = (
            context.endpoint.credential.resolve_secret() if context.endpoint.credential_id else {}
        )
        run_metrics = list(
            context.poll_run.run_metrics.select_related("device_model_metric__metric").order_by(
                "sort_order"
            )
        )
        mappings = []
        for rm in run_metrics:
            mapping = SnmpMetricMapping.objects.filter(
                public_id=rm.mapping_public_id,
                device_model_metric_id=rm.device_model_metric_id,
                device_model_metric__device_model_id=context.device.device_model_id,
                device_model_metric__is_active=True,
                is_active=True,
            ).first()
            if mapping is None:
                raise CollectorConfigurationError(
                    f"SNMP mapping missing for metric {rm.device_model_metric_id}"
                )
            mappings.append((rm.device_model_metric, mapping))
        client = self.client_class()
        results = client.get_many(
            context.endpoint.address,
            context.endpoint.port,
            config.version,
            secret,
            [m.oid for _, m in mappings],
            context.timeout_seconds,
            config.retries,
        )
        by_oid = {r.oid: r for r in results}
        envelopes, errors = [], []
        observed_at = timezone.now()
        for metric, mapping in mappings:
            result = by_oid.get(mapping.oid)
            if result is None or getattr(result, "error", None):
                errors.append(
                    MetricCollectionError(metric.id, "SNMP_READ_ERROR", "SNMP value unavailable")
                )
                continue
            decoded = SnmpValueDecoder.decode(result.value, mapping)
            if metric.metric.value_type == MetricValueType.STATE:
                envelopes.append(
                    TelemetryEnvelope.state(
                        device_id=context.device.id,
                        device_model_metric_id=metric.id,
                        observed_at=observed_at,
                        value=str(decoded),
                        source_protocol="SNMP",
                    )
                )
            else:
                envelopes.append(
                    TelemetryEnvelope.numeric(
                        device_id=context.device.id,
                        device_model_metric_id=metric.id,
                        observed_at=observed_at,
                        value=float(decoded),
                        source_protocol="SNMP",
                    )
                )
        return CollectorResult(
            tuple(envelopes), tuple(errors), {"requests": 1, "metrics": len(mappings)}
        )
