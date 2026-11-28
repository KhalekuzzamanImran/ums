from apps.reports.models import ReportRun, ReportRunStatus, ReportSchedule
from apps.reports.services.access import may_run_organization_report, validate_parameters
from apps.reports.services.core import ReportGenerationService
from apps.tenancy.worker_scope import scoped_organizations
from celery import shared_task
from croniter import croniter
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
                schedule__is_active=True,
            )
            | Q(trigger_type="MANUAL", schedule__isnull=True, requested_by__isnull=False),
            organization__tenant__public_id=tenant_id,
            id=report_run_id,
            status=ReportRunStatus.QUEUED,
            definition__is_active=True,
        )
        .first()
    )
    if run is None:
        return None
    try:
        if run.trigger_type == "MANUAL" and not may_run_organization_report(
            run.requested_by, run.organization, "reports.add_reportrun"
        ):
            raise ValueError("Report permission no longer applies.")
        run.parameters = validate_parameters(run.definition, run.parameters)
    except ValueError:
        run.status = ReportRunStatus.FAILED
        run.error_code = "REPORT_SCOPE_OR_PARAMETERS"
        run.finished_at = timezone.now()
        run.save(update_fields=["status", "error_code", "finished_at", "updated_at"])
        return None
    return str(ReportGenerationService.generate(run).public_id)


@shared_task(name="apps.reports.tasks.dispatch_due_reports")
def dispatch_due_reports():
    now = timezone.now()
    run_ids = []
    with transaction.atomic():
        schedules = list(
            ReportSchedule.objects.select_for_update(skip_locked=True, of=("self",))
            .filter(
                scoped_organizations("organization"),
                Q(definition__organization__isnull=True)
                | Q(definition__organization_id=F("organization_id")),
                definition__is_active=True,
                is_active=True,
                next_run_at__lte=now,
            )
            .select_related("definition", "organization__tenant")
            .order_by("next_run_at", "pk")[:100]
        )
        for schedule in schedules:
            run = ReportRun.objects.create(
                organization=schedule.organization,
                definition=schedule.definition,
                schedule=schedule,
                trigger_type="SCHEDULED",
                status=ReportRunStatus.QUEUED,
                output_format=schedule.output_format,
                parameters=dict(schedule.parameters),
                requested_at=now,
            )
            run_ids.append((run.id, str(schedule.organization.tenant.public_id)))
            schedule.last_run_at = now
            schedule.next_run_at = croniter(schedule.cron_expression, now).get_next(type(now))
            schedule.save(update_fields=["last_run_at", "next_run_at", "updated_at"])
    for run_id, tenant_id in run_ids:
        generate_report.delay(run_id, tenant_id)
    return len(run_ids)
