from apps.audit.models import AuditEvent
from django.utils import timezone

SENSITIVE = ("password", "secret", "token", "api_key", "community", "private_key", "authorization")


def build_changes(before, after):
    changes = {}
    for key in set(before) | set(after):
        if before.get(key) == after.get(key):
            continue
        sensitive = any(term in key.lower() for term in SENSITIVE)
        changes[key] = {
            "before": "[REDACTED]" if sensitive else before.get(key),
            "after": "[REDACTED]" if sensitive else after.get(key),
        }
    return changes


class AuditWriter:
    @staticmethod
    def write(**kwargs):
        kwargs.setdefault("occurred_at", timezone.now())
        kwargs.setdefault("outcome", "SUCCESS")
        return AuditEvent.objects.create(**kwargs)
