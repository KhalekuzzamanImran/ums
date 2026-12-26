from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from apps.telemetry.envelopes import TelemetryEnvelope


class CollectorError(Exception):
    code = "COLLECTOR_ERROR"
    retryable = False


class CollectorConfigurationError(CollectorError):
    code = "CONFIGURATION_ERROR"


class CollectorConnectionError(CollectorError):
    code = "CONNECTION_ERROR"
    retryable = True


class CollectorTimeoutError(CollectorError):
    code = "TIMEOUT"
    retryable = True


class CollectorAuthenticationError(CollectorError):
    code = "AUTHENTICATION_ERROR"


class CollectorDecodeError(CollectorError):
    code = "DECODE_ERROR"


@dataclass(frozen=True, slots=True)
class MetricCollectionError:
    device_model_metric_id: int
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class CollectorResult:
    envelopes: tuple[TelemetryEnvelope, ...]
    errors: tuple[MetricCollectionError, ...] = ()
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CollectorRuntimeContext:
    poll_run: object
    device: object
    endpoint: object
    timeout_seconds: float


class ProtocolAdapter(ABC):
    protocol_code = ""

    @abstractmethod
    def execute(self, context: CollectorRuntimeContext) -> CollectorResult:
        raise NotImplementedError


class ProtocolAdapterRegistry:
    _adapters = {}

    @classmethod
    def register(cls, adapter_class):
        cls._adapters[adapter_class.protocol_code] = adapter_class

    @classmethod
    def get(cls, protocol_code):
        adapter = cls._adapters.get(protocol_code)
        if adapter is None:
            raise CollectorConfigurationError(
                f"No collector adapter registered for {protocol_code}"
            )
        return adapter()
