import json
from datetime import UTC, datetime
from math import isfinite

from apps.configuration.models import CollectionConfigurationRevision
from apps.devices.models import Device, DeviceEndpoint
from apps.devices.protocol_setup import _mapping_contract, commissioning_scope
from apps.metrics.models import MetricValueType, MqttMetricMapping
from apps.telemetry.envelopes import TelemetryEnvelope
from apps.telemetry.models import QualityCode
from apps.telemetry.services.ingestion import TelemetryIngestionService
from apps.tenancy.worker_scope import WorkerScopeError, endpoint_relationships, scoped_organizations
from collectors.common.base import CollectorDecodeError
from collectors.mqtt.decoder import decode_message, extract_path
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.dateparse import parse_datetime

MAX_PAYLOAD_BYTES = 64 * 1024


def _delivery_contract(endpoint, topic, *, revision, qos, retained):
    config = getattr(endpoint, "mqtt_config", None)
    if config is None or not config.delivery:
        if revision is not None:
            raise WorkerScopeError("MQTT endpoint has no commissioned delivery contract.")
        return None

    latest = (
        CollectionConfigurationRevision.objects.filter(
            device_id=endpoint.device_id,
            snapshot__purpose="commissioning",
            snapshot__endpoint=str(endpoint.public_id),
            snapshot__protocol="MQTT",
        )
        .order_by("-revision")
        .first()
    )
    current_options = {
        key: getattr(config, key)
        for key in ("tls_enabled", "clean_session", "keepalive_seconds", "delivery")
    }
    credential = str(endpoint.credential.public_id) if endpoint.credential_id else None
    if (
        latest is None
        or latest.checksum != revision
        or latest.snapshot["options"] != current_options
        or latest.snapshot.get("scope") != commissioning_scope(endpoint.device)
        or latest.snapshot["address"] != endpoint.address
        or latest.snapshot["port"] != endpoint.port
        or latest.snapshot["credential"] != credential
    ):
        raise WorkerScopeError("The MQTT delivery revision is unavailable or stale.")
    if (
        type(qos) is not int
        or not 0 <= qos <= config.delivery["qos"]
        or type(retained) is not bool
        or (retained and not config.delivery["allow_retained"])
    ):
        raise WorkerScopeError("MQTT delivery metadata violates the published policy.")
    allowed = {
        item["mapping"]: item
        for item in latest.snapshot["mappings"]
        if item["topic_filter"] == topic
    }
    if not allowed:
        raise WorkerScopeError("Topic is outside the published endpoint subscriptions.")
    return allowed


def _observation_metadata(payload, mapping, *, received_at):
    timestamp = extract_path(payload, mapping.timestamp_path)
    try:
        observed_at = parse_datetime(timestamp) if isinstance(timestamp, str) else None
    except ValueError as exc:
        raise CollectorDecodeError("Invalid MQTT event timestamp.") from exc
    if observed_at is None or observed_at.utcoffset() is None or observed_at > received_at:
        raise CollectorDecodeError(
            "MQTT event timestamp must have an offset and cannot be in the future."
        )
    quality = (
        extract_path(payload, mapping.quality_path) if mapping.quality_path else QualityCode.GOOD
    )
    if quality not in QualityCode.values:
        raise CollectorDecodeError("Invalid MQTT event quality.")
    return observed_at.astimezone(UTC), quality


class MqttMessageProcessor:
    @staticmethod
    @transaction.atomic
    def process(endpoint_id, topic, payload, *, tenant_id, revision=None, qos=None, retained=None):
        if (
            not isinstance(topic, str)
            or not 1 <= len(topic) <= 512
            or any(char in topic for char in "+#\0")
            or not isinstance(payload, bytes)
            or not 1 <= len(payload) <= MAX_PAYLOAD_BYTES
        ):
            raise CollectorDecodeError("Invalid MQTT topic or payload bounds.")
        endpoint = (
            DeviceEndpoint.objects.select_for_update(of=("self",))
            .select_related("device")
            .get(
                endpoint_relationships(""),
                scoped_organizations("device__organization"),
                device__organization__tenant__public_id=tenant_id,
                id=endpoint_id,
                protocol="MQTT",
                is_active=True,
            )
        )
        config = getattr(endpoint, "mqtt_config", None)
        if config and config.delivery:
            endpoint.device = (
                Device.objects.select_for_update(of=("self",))
                .select_related("organization", "site", "location")
                .get(pk=endpoint.device_id)
            )
            device = endpoint.device
            if (
                not (device.is_active and device.site.is_active and device.organization.is_active)
                or device.site.organization_id != device.organization_id
                or (device.location_id and not device.location.is_active)
            ):
                raise WorkerScopeError("The MQTT device is outside the commissioned scope.")
        allowed = _delivery_contract(endpoint, topic, revision=revision, qos=qos, retained=retained)
        mappings = list(
            MqttMetricMapping.objects.filter(
                device_model_metric__device_model=endpoint.device.device_model,
                device_model_metric__is_active=True,
                device_model_metric__metric__is_active=True,
                topic_filter=topic,
                is_active=True,
            ).select_related("device_model_metric__metric__canonical_unit")
        )
        received_at = datetime.now(UTC)
        decoded = None
        if allowed is not None:
            try:
                actual = {
                    str(mapping.public_id): _mapping_contract(mapping, {"delivery": True})
                    for mapping in mappings
                }
                if actual != allowed:
                    raise WorkerScopeError("MQTT measurement mappings changed after publication.")
                decoded = json.loads(payload)
            except WorkerScopeError:
                raise
            except (ValidationError, ValueError, RecursionError) as exc:
                raise CollectorDecodeError("Invalid commissioned MQTT payload or mapping.") from exc
        envelopes = []
        for mapping in mappings:
            value = decode_message(payload, mapping)
            observed_at, quality = (
                _observation_metadata(decoded, mapping, received_at=received_at)
                if allowed is not None
                else (received_at, QualityCode.GOOD)
            )
            kwargs = dict(
                device_id=endpoint.device_id,
                device_model_metric_id=mapping.device_model_metric_id,
                observed_at=observed_at,
                value=value,
                quality=quality,
                source_protocol="MQTT",
            )
            if mapping.device_model_metric.metric.value_type == MetricValueType.STATE:
                if allowed is not None and (
                    not isinstance(value, str) or not 1 <= len(value) <= 512
                ):
                    raise CollectorDecodeError("MQTT state must be a bounded string.")
                envelopes.append(TelemetryEnvelope.state(**kwargs))
            else:
                try:
                    numeric = float(value)
                except (TypeError, ValueError, OverflowError) as exc:
                    raise CollectorDecodeError(
                        "MQTT numeric mapping did not yield a number."
                    ) from exc
                if not isfinite(numeric) or isinstance(value, bool):
                    raise CollectorDecodeError(
                        "MQTT numeric mapping did not yield a finite number."
                    )
                kwargs["value"] = numeric
                envelopes.append(TelemetryEnvelope.numeric(**kwargs))
        if envelopes:
            return TelemetryIngestionService.ingest(
                envelopes, source_protocol="MQTT", tenant_id=tenant_id, endpoint_id=endpoint_id
            )
        return None
