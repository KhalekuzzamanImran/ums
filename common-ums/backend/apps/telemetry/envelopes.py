import hashlib
from dataclasses import dataclass
from datetime import datetime

from apps.telemetry.models import QualityCode


@dataclass(frozen=True, slots=True)
class TelemetryEnvelope:
    device_id: int
    device_model_metric_id: int
    observed_at: datetime
    value: float | str
    value_type: str
    source_protocol: str
    quality: str = QualityCode.GOOD

    @property
    def event_key(self):
        raw = (
            f"{self.device_id}|{self.device_model_metric_id}|{self.observed_at.isoformat()}|"
            f"{self.value_type}|{self.source_protocol}"
        )
        return hashlib.sha256(raw.encode()).hexdigest()

    @classmethod
    def numeric(cls, **kwargs):
        return cls(value_type="NUMERIC", **kwargs)

    @classmethod
    def state(cls, **kwargs):
        return cls(value_type="STATE", **kwargs)
