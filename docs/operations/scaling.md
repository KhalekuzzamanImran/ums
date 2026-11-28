# Scaling

Scale based on measured bottlenecks:

- Growing SNMP queue: scale SNMP workers after checking device/network limits.
- Growing Modbus queue: inspect gateway concurrency before adding workers.
- Growing telemetry ingestion lag: scale ingestion workers and inspect PostgreSQL/Timescale throughput.
- API latency: inspect query plans, PgBouncer pool pressure, Redis and Gunicorn saturation.
- Report backlog: scale the reports queue independently.

Queue age is more useful than queue depth alone. Monitor scheduler dispatch lag and telemetry ingestion lag.
