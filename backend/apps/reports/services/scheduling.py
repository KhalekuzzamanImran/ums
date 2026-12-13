from datetime import UTC, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from apps.audit.services.writer import AuditWriter
from apps.licensing.continuity import require_platform_operation
from apps.reports.models import ReportDefinition, ReportFormat, ReportRun, ReportSchedule
from apps.reports.services.access import authorize_report_data, validate_parameters
from croniter import croniter
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.utils import timezone


def next_slot(expression, zone_name, after):
    try:
        zone = ZoneInfo(zone_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("Use a valid IANA timezone.") from exc
    if len(expression.split()) != 5 or not croniter.is_valid(expression):
        raise ValueError("Use a valid five-field cron expression.")
    local = after.astimezone(zone).replace(tzinfo=None)
    recurrence = croniter(expression, local)
    # Use the first occurrence of an ambiguous local time and skip nonexistent times.
    for _ in range(180):
        candidate = recurrence.get_next(type(after))
        instant = candidate.replace(tzinfo=zone, fold=0).astimezone(UTC)
        if instant > after and instant.astimezone(zone).replace(tzinfo=None) == candidate:
            return instant
    raise ValueError("No valid report recurrence could be found.")


def materialize_parameters(schedule, slot):
    if not isinstance(schedule.parameters, dict):
        raise ValueError("Report parameters must be an object.")
    parameters = dict(schedule.parameters)
    if schedule.lookback_hours is not None:
        if not 1 <= schedule.lookback_hours <= 744 or {"start", "end"} & parameters.keys():
            raise ValueError("Use a 1 to 744 hour lookback without explicit start or end.")
        end = slot.astimezone(UTC)
        parameters.update(
            start=(end - timedelta(hours=schedule.lookback_hours)).isoformat(),
            end=end.isoformat(),
        )
    return validate_parameters(schedule.definition, parameters)


def authorized_scheduled_parameters(schedule, slot):
    if (
        not schedule.execution_actor_id
        or not schedule.definition.is_active
        or schedule.definition.organization_id not in (None, schedule.organization_id)
        or schedule.output_format not in ReportFormat.values
        or schedule.output_format not in schedule.definition.allowed_formats
    ):
        raise PermissionDenied("Scheduled report configuration is unavailable.")
    require_platform_operation(schedule.organization.tenant, "report_generation")
    parameters = materialize_parameters(schedule, slot)
    run = ReportRun(
        definition=schedule.definition,
        organization=schedule.organization,
        requested_by=schedule.execution_actor,
        trigger_type="SCHEDULED",
        scheduled_handler_key=schedule.definition.handler_key,
        parameters=parameters,
    )
    authorize_report_data(schedule.execution_actor, schedule.organization, run)
    return parameters


@transaction.atomic
def configure_schedule(
    *,
    organization,
    actor,
    definition_id,
    name,
    expression,
    zone,
    output_format,
    parameters,
    lookback_hours=None,
    now=None,
):
    now = now or timezone.now()
    definition = ReportDefinition.objects.get(
        Q(organization=organization) | Q(organization__isnull=True),
        public_id=definition_id,
        is_active=True,
    )
    schedule = ReportSchedule(
        organization=organization,
        definition=definition,
        execution_actor=actor,
        name=name,
        cron_expression=expression,
        timezone=zone,
        output_format=output_format,
        parameters=parameters,
        lookback_hours=lookback_hours,
        is_active=False,
    )
    schedule.full_clean()
    next_slot(expression, zone, now)
    authorized_scheduled_parameters(schedule, now)
    schedule.save()
    _audit(schedule, actor, "SCHEDULE_CREATED")
    return schedule


@transaction.atomic
def set_schedule_active(*, organization, actor, schedule_id, active, now=None):
    schedule = ReportSchedule.objects.select_for_update().get(
        organization=organization,
        execution_actor=actor,
        public_id=schedule_id,
    )
    if active:
        now = now or timezone.now()
        authorized_scheduled_parameters(schedule, now)
        if schedule.is_active:
            return schedule
        schedule.next_run_at = next_slot(schedule.cron_expression, schedule.timezone, now)
    else:
        if not schedule.is_active:
            return schedule
        schedule.next_run_at = None
    schedule.is_active = active
    schedule.save(update_fields=["next_run_at", "is_active", "updated_at"])
    _audit(schedule, actor, "SCHEDULE_ACTIVATED" if active else "SCHEDULE_DEACTIVATED")
    return schedule


def _audit(schedule, actor, action):
    AuditWriter.write(
        category="REPORTS",
        action=action,
        actor_user=actor,
        organization=schedule.organization,
        object_type="ReportSchedule",
        object_id=str(schedule.public_id),
    )
