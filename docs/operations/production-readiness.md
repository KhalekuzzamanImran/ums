# Production readiness

Before production:

- Commit reviewed Django migrations.
- Use production settings with `DEBUG=False`, strict hosts/CORS, HTTPS, secure cookies, and a non-development secret.
- Store credential encryption keys, DB/Redis/object-storage credentials in a real secret manager.
- Put PgBouncer in front of PostgreSQL after validating transaction-pooling compatibility.
- Restrict `/metrics/` to Prometheus.
- Run API/collector/telemetry load tests and define SLOs for API latency, scheduler dispatch lag, telemetry ingestion lag, and collector success rate.
- Verify Timescale compression/retention policies.
- Configure encrypted off-host database/object backups.
- Complete and time a restore exercise.
- Keep worker queues isolated by workload.
- Ensure Modbus gateway concurrency is constrained with distributed locks in the deployment environment.
