import hashlib
import json

from apps.configuration.models import CollectionConfigurationRevision
from django.db import transaction


class CollectionConfigurationService:
    @staticmethod
    def resolve(assignment):
        profile = assignment.profile
        metrics = {
            item.device_model_metric_id
            for item in profile.profile_metrics.filter(is_enabled=True).select_related(
                "device_model_metric"
            )
        }
        metrics.difference_update(set(assignment.disabled_metric_ids or []))
        metrics.update(set(assignment.enabled_metric_ids or []))
        return {
            "profile_id": profile.id,
            "interval_seconds": assignment.interval_override_seconds or profile.interval_seconds,
            "timeout_seconds": assignment.timeout_override_seconds or profile.timeout_seconds,
            "retry_count": assignment.retry_override_count
            if assignment.retry_override_count is not None
            else profile.retry_count,
            "metric_ids": sorted(metrics),
        }

    @classmethod
    @transaction.atomic
    def create_revision(cls, assignment, actor=None):
        return cls.publish_snapshot(assignment.device, cls.resolve(assignment), actor=actor)

    @staticmethod
    @transaction.atomic
    def publish_snapshot(device, snapshot, *, actor=None):
        type(device).objects.select_for_update().get(pk=device.pk)
        canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
        checksum = hashlib.sha256(canonical.encode()).hexdigest()
        latest = (
            CollectionConfigurationRevision.objects.filter(device=device)
            .order_by("-revision")
            .first()
        )
        if latest and latest.checksum == checksum:
            return latest
        revision = 1 if latest is None else latest.revision + 1
        return CollectionConfigurationRevision.objects.create(
            device=device,
            revision=revision,
            snapshot=snapshot,
            checksum=checksum,
            created_by=actor,
        )
