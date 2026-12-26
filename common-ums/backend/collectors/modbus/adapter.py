from apps.metrics.models import MetricValueType, ModbusMetricMapping
from apps.telemetry.envelopes import TelemetryEnvelope
from collectors.common.base import (
    CollectorConfigurationError,
    CollectorResult,
    MetricCollectionError,
    ProtocolAdapter,
)
from collectors.modbus.client import ModbusClient
from collectors.modbus.decoder import decode_registers
from django.utils import timezone


class ModbusTcpAdapter(ProtocolAdapter):
    protocol_code = "MODBUS_TCP"
    client_class = ModbusClient

    def execute(self, context):
        try:
            config = context.endpoint.modbus_config
        except Exception as exc:
            raise CollectorConfigurationError("Modbus endpoint configuration is missing") from exc
        envelopes, errors = [], []
        observed_at = timezone.now()
        for rm in context.poll_run.run_metrics.select_related(
            "device_model_metric__metric"
        ).order_by("sort_order"):
            mapping = ModbusMetricMapping.objects.filter(
                public_id=rm.mapping_public_id,
                device_model_metric_id=rm.device_model_metric_id,
                device_model_metric__device_model_id=context.device.device_model_id,
                device_model_metric__is_active=True,
                is_active=True,
            ).first()
            if mapping is None:
                raise CollectorConfigurationError(
                    f"Modbus mapping missing for metric {rm.device_model_metric_id}"
                )
            try:
                registers = self.client_class().read_registers(
                    context.endpoint.address,
                    context.endpoint.port,
                    config.unit_id,
                    mapping.function_code,
                    mapping.address,
                    mapping.register_count,
                    context.timeout_seconds,
                )
                value = decode_registers(registers, mapping)
                if rm.device_model_metric.metric.value_type == MetricValueType.STATE:
                    envelopes.append(
                        TelemetryEnvelope.state(
                            device_id=context.device.id,
                            device_model_metric_id=rm.device_model_metric_id,
                            observed_at=observed_at,
                            value=str(value),
                            source_protocol="MODBUS_TCP",
                        )
                    )
                else:
                    envelopes.append(
                        TelemetryEnvelope.numeric(
                            device_id=context.device.id,
                            device_model_metric_id=rm.device_model_metric_id,
                            observed_at=observed_at,
                            value=float(value),
                            source_protocol="MODBUS_TCP",
                        )
                    )
            except Exception:
                errors.append(
                    MetricCollectionError(
                        rm.device_model_metric_id, "MODBUS_READ_ERROR", "Modbus metric read failed"
                    )
                )
        return CollectorResult(
            tuple(envelopes), tuple(errors), {"metrics": len(envelopes) + len(errors)}
        )
