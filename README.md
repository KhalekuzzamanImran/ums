# Debonair Utility Management System

Debonair is a modular-monolith Django backend for multi-tenant utility/DCIM/industrial telemetry. This repository contains the architecture implemented through Phase 14: foundation, identity/tenancy, catalog, inventory/connectivity, metrics, collection configuration, scheduler, Timescale telemetry, business intelligence, operations, reporting/audit, production API/RBAC, protocol collector runtime, and production hardening/observability.

## Final tenancy model

```text
Organization
├── OrganizationUnit: GROUP / CONCERN
├── Site (belongs to a CONCERN)
│   └── Location
│       └── nested Location
└── User -> OrganizationMembership -> optional Site -> Role -> Django Permissions
```

`OrganizationMembership.site = NULL` means organization-wide access. A specific site means site-scoped access.

## Runtime flow

```text
CollectionProfile -> ConfigurationRevision -> CollectionSchedule -> PollRun
    -> SNMP / Modbus adapter -> TelemetryEnvelope -> IngestionBatch
    -> TimescaleDB -> Latest Values / Aggregates -> BI -> Alerts -> Reports

MQTT Broker -> MQTT consumer -> TelemetryEnvelope -> same telemetry ingestion path
SNMP Trap -> trap receiver -> TrapEvent -> alert lifecycle
```

## Quick start

1. Copy `.env.example` to `.env` and replace the credential encryption key with a valid Fernet key.
2. Start infrastructure and API:

```bash
docker compose up -d --wait db redis
docker compose build
docker compose run --rm --no-deps api python manage.py migrate
docker compose run --rm --no-deps api python manage.py configure_timescale
docker compose up -d
```

The development stack runs a read-only migration check before starting the API,
scheduler, and workers. Run the migration step against your intended development
database before starting the full stack.

For updates to an existing development stack, inspect the migration plan
against the intended development database before applying it. Confirm the
database identity and backup readiness before running `migrate`.

```powershell
docker compose run --rm --no-deps api python manage.py migrate --plan
# After confirming the target and backup:
docker compose run --rm --no-deps api python manage.py migrate
if ($LASTEXITCODE -ne 0) { throw "Development migration failed." }
docker compose up -d
if ($LASTEXITCODE -ne 0) { throw "Development startup failed." }
docker compose ps -a
docker compose logs --tail 50 schema-check scheduler-worker celery-beat
```

`schema-check` is a one-shot service. Exit code 0 means the migration check
passed. `celery-beat` publishes scheduled tasks and `scheduler-worker` executes
them.

3. Create a Django superuser:

```bash
docker compose exec api python manage.py createsuperuser
```

4. API documentation: `http://localhost:8000/api/docs/`
5. Liveness: `http://localhost:8000/health/live/`
6. Readiness: `http://localhost:8000/health/ready/`

## Migration note

Reviewed Django migrations are tracked in this repository. Apply them with
`manage.py migrate` as a controlled deployment step; do not run
`makemigrations` independently on production replicas. `scripts/bootstrap.sh`
currently runs both migration generation and application, so treat it as a
development helper and do not run it against an operational database.

## Validation

```bash
uv run --locked --extra dev ruff check .
uv run --locked --extra dev ruff format --check .
uv run --locked --extra dev pytest
uv run --locked python backend/manage.py check --settings=config.settings.local
uv run --locked python backend/manage.py verify_runtime_dependencies --settings=config.settings.local
uv run --locked python backend/manage.py verify_timescale_policies --settings=config.settings.local
uv run --locked python backend/manage.py validate_collection_runtime --settings=config.settings.local
```

## Security

- Device credentials are encrypted using Fernet keys supplied outside the database.
- Secrets are never exposed in serializers or model string representations.
- API tenant access is scoped through organization/site memberships and Django permissions.
- Audit events are append-only at the application layer.
- Production settings reject the local fallback secret key.
- Report/object storage is private by design.

## Collector runtime

SNMP and Modbus adapters are real transport wrappers using `pysnmp` and `pymodbus`. The clients are deliberately injectable for deterministic unit/integration testing. MQTT message decoding/ingestion is implemented independently from polling because MQTT is a subscription protocol.

## Production topology

Run the same application image with separate commands/processes for API, scheduler, SNMP workers, Modbus workers, telemetry/business/operations/report workers, MQTT consumer, and trap receiver. Use PgBouncer and private object storage in production, and scrape `/metrics/` only from the monitoring network.

See `docs/architecture/overview.md`, `docs/operations/production-readiness.md`, and `docs/operations/disaster-recovery.md`.
