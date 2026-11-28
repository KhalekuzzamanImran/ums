from datetime import UTC, datetime

from apps.devices.models import DeviceEndpoint
from apps.metrics.models import MetricValueType, MqttMetricMapping
from apps.telemetry.envelopes import TelemetryEnvelope
from apps.telemetry.services.ingestion import TelemetryIngestionService
from apps.tenancy.worker_scope import device_relationships, scoped_organizations
from collectors.mqtt.decoder import decode_message


class MqttMessageProcessor:
    @staticmethod
    def process(endpoint_id, topic, payload, *, tenant_id):
        endpoint = DeviceEndpoint.objects.select_related("device").get(
            device_relationships("device"),
            scoped_organizations("device__organization"),
            device__organization__tenant__public_id=tenant_id,
            id=endpoint_id,
            protocol="MQTT",
            is_active=True,
        )
        mappings = MqttMetricMapping.objects.filter(
            device_model_metric__device_model=endpoint.device.device_model,
            topic_filter=topic,
            is_active=True,
        ).select_related("device_model_metric__metric")
        observed_at = datetime.now(UTC)
        envelopes = []
        for mapping in mappings:
            value = decode_message(payload, mapping)
            kwargs = dict(
                device_id=endpoint.device_id,
                device_model_metric_id=mapping.device_model_metric_id,
                observed_at=observed_at,
                value=value,
                source_protocol="MQTT",
            )
            if mapping.device_model_metric.metric.value_type == MetricValueType.STATE:
                envelopes.append(TelemetryEnvelope.state(**kwargs))
            else:
                kwargs["value"] = float(value)
                envelopes.append(TelemetryEnvelope.numeric(**kwargs))
        if envelopes:
            return TelemetryIngestionService.ingest(
                envelopes, source_protocol="MQTT", tenant_id=tenant_id, endpoint_id=endpoint_id
            )
        return None
