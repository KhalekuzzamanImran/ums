from time import monotonic

from apps.scheduler.services.runtime import PollRunService
from apps.telemetry.services.ingestion import TelemetryIngestionService
from collectors.common.base import CollectorError, CollectorRuntimeContext, ProtocolAdapterRegistry
from collectors.common.security import sanitize_error_message
from libs.metrics import COLLECTOR_DURATION, COLLECTOR_ERRORS, COLLECTOR_POINTS, COLLECTOR_RUNS


class CollectorExecutionService:
    @classmethod
    def execute(cls, poll_run_id, worker_id=""):
        claimed = PollRunService.claim(poll_run_id, worker_id=worker_id)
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
            ingestion = TelemetryIngestionService.ingest(
                result.envelopes, source_protocol=run.endpoint.protocol, poll_run=run
            )
            status = "success" if not result.errors else "partial" if result.envelopes else "failed"
            COLLECTOR_RUNS.labels(protocol=protocol, status=status).inc()
            COLLECTOR_POINTS.labels(protocol=protocol, status="success").inc(len(result.envelopes))
            COLLECTOR_POINTS.labels(protocol=protocol, status="failed").inc(len(result.errors))
            return PollRunService.finish(
                run,
                attempt,
                succeeded=len(result.envelopes),
                failed=len(result.errors),
                metadata={"ingestion_batch_id": ingestion.batch_id, **result.metadata},
            )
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
