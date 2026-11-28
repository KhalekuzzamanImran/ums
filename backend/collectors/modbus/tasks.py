from celery import shared_task
from collectors.bootstrap import bootstrap_collectors
from collectors.common.execution import CollectorExecutionService


@shared_task(bind=True, name="collectors.modbus.execute_poll_run", max_retries=3)
def execute_poll_run(self, poll_run_id, tenant_id):
    bootstrap_collectors()
    try:
        CollectorExecutionService.execute(
            poll_run_id,
            tenant_id=tenant_id,
            protocol="MODBUS_TCP",
            worker_id=self.request.hostname or "",
        )
    except Exception as exc:
        raise self.retry(exc=exc, countdown=min(30, 2**self.request.retries)) from exc
