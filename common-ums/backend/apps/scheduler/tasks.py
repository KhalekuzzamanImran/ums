from apps.scheduler.models import PollRun
from apps.scheduler.services.runtime import SchedulerService
from celery import shared_task


@shared_task(name="apps.scheduler.tasks.dispatch_due_schedules")
def dispatch_due_schedules():
    run_ids = SchedulerService.dispatch_due()
    for run_id in run_ids:
        run = PollRun.objects.select_related("endpoint", "device__organization__tenant").get(
            id=run_id
        )
        if run.endpoint.protocol == "SNMP":
            from collectors.snmp.tasks import execute_poll_run
        elif run.endpoint.protocol == "MODBUS_TCP":
            from collectors.modbus.tasks import execute_poll_run
        else:
            continue
        execute_poll_run.delay(
            poll_run_id=run_id, tenant_id=str(run.device.organization.tenant.public_id)
        )
    return len(run_ids)


@shared_task(name="apps.scheduler.tasks.recover_stale_runs")
def recover_stale_runs():
    return SchedulerService.recover_stale()
