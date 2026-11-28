from apps.reports.models import ReportRun, ReportRunStatus, ReportSchedule
from apps.reports.services.core import ReportGenerationService
from celery import shared_task
from croniter import croniter
from django.db import transaction
from django.utils import timezone


@shared_task(name="apps.reports.tasks.generate_report")
def generate_report(report_run_id):
    return str(ReportGenerationService.generate(ReportRun.objects.get(id=report_run_id)).public_id)


@shared_task(name="apps.reports.tasks.dispatch_due_reports")
def dispatch_due_reports():
    now = timezone.now()
    run_ids = []
    with transaction.atomic():
        schedules = list(
            ReportSchedule.objects.select_for_update(skip_locked=True)
            .filter(is_active=True, next_run_at__lte=now)
            .select_related("definition", "organization")[:100]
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
            run_ids.append(run.id)
            schedule.last_run_at = now
            schedule.next_run_at = croniter(schedule.cron_expression, now).get_next(type(now))
            schedule.save(update_fields=["last_run_at", "next_run_at", "updated_at"])
    for run_id in run_ids:
        generate_report.delay(run_id)
    return len(run_ids)
