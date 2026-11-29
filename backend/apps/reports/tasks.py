from apps.reports.models import ReportRun, ReportRunStatus, ReportSchedule
from apps.reports.services.access import (
    authorize_report_data,
    may_run_organization_report,
    validate_parameters,
)
from apps.reports.services.core import ReportGenerationService
from apps.reports.services.scheduling import authorized_scheduled_parameters, next_slot
from apps.tenancy.worker_scope import scoped_organizations
from celery import shared_task
from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone


@shared_task(name="apps.reports.tasks.generate_report")
@transaction.atomic
def generate_report(report_run_id, tenant_id):
    run = (
        ReportRun.objects.select_for_update(of=("self",))
        .filter(
            scoped_organizations("organization"),
            Q(definition__organization__isnull=True)
            | Q(definition__organization_id=F("organization_id")),
            Q(
                trigger_type="SCHEDULED",
                schedule__organization_id=F("organization_id"),
                schedule__definition_id=F("definition_id"),
            )
            | Q(trigger_type="MANUAL", schedule__isnull=True, requested_by__isnull=False),
            organization__tenant__public_id=tenant_id,
            id=report_run_id,
            status=ReportRunStatus.QUEUED,
            definition__is_active=True,
        )
        .select_related("organization", "definition", "requested_by", "schedule")
        .first()
    )
    if run is None:
        return None
    try:
        parameters = validate_parameters(run.definition, run.parameters)
        if run.trigger_type == "SCHEDULED":
            if (
                not settings.REPORT_API_ENABLED
                or not run.scheduled_for
                or not run.requested_by_id
                or not run.schedule.is_active
                or run.schedule.execution_actor_id != run.requested_by_id
                or run.output_format not in run.definition.allowed_formats
                or parameters != run.parameters
            ):
                raise PermissionDenied
            authorize_report_data(run.requested_by, run.organization, run)
        run.parameters = parameters
        if run.trigger_type == "MANUAL" and not may_run_organization_report(
            run.requested_by, run.organization, "reports.add_reportrun"
        ):
            raise ValueError("Report permission no longer applies.")
    except (ObjectDoesNotExist, PermissionDenied, ValueError):
        run.status = ReportRunStatus.FAILED
        run.error_code = "REPORT_SCOPE_OR_PARAMETERS"
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "error_code", "finished_at", "updated_at"])
        return None
    return str(ReportGenerationService.generate(run).public_id)


@shared_task(name="apps.reports.tasks.dispatch_due_reports")
def dispatch_due_reports():
    if not settings.REPORT_API_ENABLED:
        return 0
    now = timezone.now()
    created_count = 0
    with transaction.atomic():
        schedules = list(
            ReportSchedule.objects.select_for_update(skip_locked=True, of=("self",))
            .filter(
                scoped_organizations("organization"),
                Q(definition__organization__isnull=True)
                | Q(definition__organization_id=F("organization_id")),
                definition__is_active=True,
                execution_actor__isnull=False,
                is_active=True,
                next_run_at__lte=now,
            )
            .select_related("definition", "organization__tenant", "execution_actor")
            .order_by("next_run_at", "pk")[:100]
        )
        for schedule in schedules:
            slot = schedule.next_run_at
            try:
                following = next_slot(schedule.cron_expression, schedule.timezone, now)
            except ValueError:
                schedule.is_active = False
                schedule.next_run_at = None
                schedule.save(update_fields=["is_active", "next_run_at", "updated_at"])
                continue
            try:
                parameters = authorized_scheduled_parameters(schedule, slot)
            except (ObjectDoesNotExist, PermissionDenied, ValueError):
                schedule.next_run_at = following
                schedule.save(update_fields=["next_run_at", "updated_at"])
                continue
            _, created = ReportRun.objects.get_or_create(
                schedule=schedule,
                scheduled_for=slot,
                defaults={
                    "organization": schedule.organization,
                    "definition": schedule.definition,
                    "requested_by": schedule.execution_actor,
                    "trigger_type": "SCHEDULED",
                    "scheduled_handler_key": schedule.definition.handler_key,
                    "status": ReportRunStatus.QUEUED,
                    "output_format": schedule.output_format,
                    "parameters": parameters,
                    "requested_at": now,
                },
            )
            created_count += created
            schedule.last_run_at = slot
            schedule.next_run_at = following
            schedule.save(update_fields=["last_run_at", "next_run_at", "updated_at"])
    # A committed run remains eligible for publication after broker or dispatcher failure.
    queued = list(
        ReportRun.objects.filter(
            scoped_organizations("organization"),
            trigger_type="SCHEDULED",
            status=ReportRunStatus.QUEUED,
            scheduled_for__isnull=False,
        )
        .order_by("requested_at", "pk")
        .values_list("pk", "organization__tenant__public_id")[:100]
    )
    for run_id, tenant_id in queued:
        transaction.on_commit(
            lambda run_id=run_id, tenant_id=tenant_id: generate_report.delay(run_id, str(tenant_id))
        )
    return created_count
