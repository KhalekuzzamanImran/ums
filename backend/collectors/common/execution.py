from time import monotonic

from apps.scheduler.services.runtime import PollRunService
from apps.telemetry.services.ingestion import TelemetryIngestionService
from apps.tenancy.worker_scope import WorkerScopeError
from collectors.common.base import CollectorError, CollectorRuntimeContext, ProtocolAdapterRegistry
from collectors.common.security import sanitize_error_message
from django.db import transaction
from libs.metrics import COLLECTOR_DURATION, COLLECTOR_ERRORS, COLLECTOR_POINTS, COLLECTOR_RUNS


class CollectorExecutionService:
    @classmethod
    def execute(cls, poll_run_id, *, tenant_id, protocol, worker_id=""):
        claimed = PollRunService.claim(
            poll_run_id, tenant_id=tenant_id, protocol=protocol, worker_id=worker_id
        )
        if claimed is None:
            return None
        run, attempt = claimed
        started = monotonic()
        protocol = run.endpoint.protocol
        try:
            adapter = ProtocolAdapterRegistry.get(protocol)
            timeout = float(run.configuration_revision.snapshot.get("timeout_seconds", 3))
            result = adapter.execute(
                CollectorRuntimeContext(run, run.device, run.endpoint, timeout)
            )
            with transaction.atomic():
                if not PollRunService.lock_current_attempt(run, attempt):
                    run.refresh_from_db()
                    return run
                ingestion = TelemetryIngestionService.ingest(
                    result.envelopes,
                    source_protocol=protocol,
                    tenant_id=tenant_id,
                    endpoint_id=run.endpoint_id,
                    poll_run=run,
                )
                finished = PollRunService.finish(
                    run,
                    attempt,
                    succeeded=len(result.envelopes),
                    failed=len(result.errors),
                    metadata={"ingestion_batch_id": ingestion.batch_id, **result.metadata},
                )
            status = "success" if not result.errors else "partial" if result.envelopes else "failed"
            COLLECTOR_RUNS.labels(protocol=protocol, status=status).inc()
            COLLECTOR_POINTS.labels(protocol=protocol, status="success").inc(len(result.envelopes))
            COLLECTOR_POINTS.labels(protocol=protocol, status="failed").inc(len(result.errors))
            return finished
        except WorkerScopeError:
            PollRunService.fail(
                run, attempt, "INGESTION_SCOPE_REJECTED", "Ingestion ownership check rejected."
            )
            return run
        except CollectorError as exc:
            COLLECTOR_RUNS.labels(protocol=protocol, status="failed").inc()
            COLLECTOR_ERRORS.labels(protocol=protocol, error_code=exc.code).inc()
            retry = PollRunService.fail(
                run, attempt, exc.code, sanitize_error_message(exc), retryable=exc.retryable
            )
            if retry:
                raise
            return run
        finally:
            COLLECTOR_DURATION.labels(protocol=protocol).observe(monotonic() - started)
