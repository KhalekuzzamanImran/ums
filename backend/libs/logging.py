import json
import logging
from datetime import UTC, datetime

SENSITIVE = {"password", "secret", "token", "community", "auth_key", "privacy_key", "authorization"}


def redact_mapping(data: dict) -> dict:
    return {
        key: "***REDACTED***" if key.lower() in SENSITIVE else value for key, value in data.items()
    }


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in ("request_id", "organization_id", "poll_run_id", "protocol", "worker"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = str(value)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)
