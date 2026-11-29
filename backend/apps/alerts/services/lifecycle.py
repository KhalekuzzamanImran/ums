import hashlib
from datetime import timedelta

from apps.alerts.models import AlertInstance, AlertOccurrence, AlertRule, AlertStatus
from django.db import transaction
from django.db.models import Q
from django.utils import timezone


class AlertLifecycleService:
    @staticmethod
    def dedup_key(rule_id, device_id=None):
        return hashlib.sha256(f"{rule_id}|{device_id or ''}".encode()).hexdigest()

    @classmethod
    @transaction.atomic
    def trigger(
        cls,
        rule,
        device=None,
        title=None,
        message="",
        numeric_value=None,
        state_value="",
        context=None,
        occurrence_details=None,
    ):
        # Serialize the first trigger as well as updates to an existing incident.
        repeat_seconds = (
            AlertRule.objects.select_for_update()
            .values_list("repeat_notification_seconds", flat=True)
            .get(pk=rule.pk)
        )
        now = timezone.now()
        key = cls.dedup_key(rule.id, device.id if device else None)
        alert = (
            AlertInstance.objects.select_for_update()
            .filter(dedup_key=key, status__in=[AlertStatus.OPEN, AlertStatus.ACKNOWLEDGED])
            .first()
        )
        created = alert is None
        details = dict(occurrence_details or {})
        if created:
            alert = AlertInstance.objects.create(
                rule=rule,
                organization=rule.organization,
                site=device.site if device else rule.site,
                device=device,
                dedup_key=key,
                severity=rule.severity,
                title=title or rule.name,
                message=message,
                first_triggered_at=now,
                last_triggered_at=now,
                context=context or {},
            )
            occurrence = "TRIGGERED"
        else:
            alert.last_triggered_at = now
            alert.occurrence_count += 1
            alert.message = message
            alert.save(
                update_fields=["last_triggered_at", "occurrence_count", "message", "updated_at"]
            )
            occurrence = "REPEATED"
            if repeat_seconds:
                cutoff = now - timedelta(seconds=repeat_seconds)
                recent_notification = alert.occurrences.filter(
                    Q(details__notification_eligible=True)
                    | Q(details__notification_eligible__isnull=True),
                    occurrence_type__in=("TRIGGERED", "REPEATED"),
                    occurred_at__gt=cutoff,
                ).exists()
                details["notification_eligible"] = not recent_notification
        AlertOccurrence.objects.create(
            alert=alert,
            occurrence_type=occurrence,
            occurred_at=now,
            numeric_value=numeric_value,
            state_value=state_value,
            details=details,
        )
        return alert, created

    @staticmethod
    @transaction.atomic
    def acknowledge(alert, user):
        locked = AlertInstance.objects.select_for_update().get(id=alert.id)
        if locked.status == AlertStatus.RESOLVED:
            return locked
        locked.status = AlertStatus.ACKNOWLEDGED
        locked.acknowledged_at = timezone.now()
        locked.acknowledged_by = user
        locked.save(update_fields=["status", "acknowledged_at", "acknowledged_by", "updated_at"])
        AlertOccurrence.objects.create(
            alert=locked, occurrence_type="ACKNOWLEDGED", occurred_at=timezone.now()
        )
        return locked

    @staticmethod
    @transaction.atomic
    def resolve(alert, *, details=None):
        locked = AlertInstance.objects.select_for_update().get(id=alert.id)
        if locked.status != AlertStatus.RESOLVED:
            locked.status = AlertStatus.RESOLVED
            locked.resolved_at = timezone.now()
            locked.save(update_fields=["status", "resolved_at", "updated_at"])
            AlertOccurrence.objects.create(
                alert=locked,
                occurrence_type="RESOLVED",
                occurred_at=timezone.now(),
                details=details or {},
            )
        return locked
