from apps.configuration.models import DeviceCollectionAssignment
from apps.configuration.services.resolver import CollectionConfigurationService
from apps.scheduler.models import CollectionSchedule
from django.db import transaction
from django.utils import timezone


class CollectionScheduleService:
    @classmethod
    @transaction.atomic
    def rebuild_for_assignment(cls, assignment, actor=None):
        revision = CollectionConfigurationService.create_revision(assignment, actor=actor)
        endpoint = (
            assignment.device.endpoints.filter(is_active=True, is_primary=True).first()
            or assignment.device.endpoints.filter(is_active=True).first()
        )
        if endpoint is None:
            raise ValueError("Device has no active endpoint")
        snapshot = revision.snapshot
        schedule, _ = CollectionSchedule.objects.update_or_create(
            device=assignment.device,
            defaults={
                "endpoint": endpoint,
                "configuration_revision": revision,
                "interval_seconds": snapshot["interval_seconds"],
                "timeout_seconds": snapshot["timeout_seconds"],
                "retry_count": snapshot["retry_count"],
                "next_run_at": timezone.now(),
                "is_active": assignment.is_active and assignment.device.is_active,
            },
        )
        return schedule

    @classmethod
    def rebuild_all(cls):
        schedules = []
        for assignment in DeviceCollectionAssignment.objects.filter(is_active=True).select_related(
            "device", "profile"
        ):
            schedules.append(cls.rebuild_for_assignment(assignment))
        return schedules
