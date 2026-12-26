# Phase implementation map

- Phase 1 — foundation: `pyproject.toml`, settings, Docker, Compose, Celery, pytest/Ruff, GitLab CI.
- Phase 2 — identity/tenancy: `apps/users`, `apps/organizations`, memberships/roles/Django permissions, recursive locations.
- Phase 3 — catalog: `apps/catalog`, `apps/protocols` capabilities.
- Phase 4 — inventory/connectivity: `apps/devices`, `apps/credentials`, endpoint protocol configs.
- Phase 5 — metric system: `apps/metrics` and SNMP/Modbus/MQTT mappings.
- Phase 6 — collection configuration: `apps/configuration` profiles, assignments, revisions, schedule rebuild.
- Phase 7 — scheduler runtime: `apps/scheduler` schedules, PollRuns, attempts, mapping snapshots, stale recovery.
- Phase 8 — telemetry: `apps/telemetry`, normalized envelopes, numeric/state storage, latest values, Timescale configuration command.
- Phase 9 — business intelligence: `apps/business`, contracts, tariffs, emissions, formulas, bindings, calculators.
- Phase 10 — operations: `apps/alerts`, `apps/notifications`, trap processor, lifecycle/dedup/maintenance models.
- Phase 11 — reporting/audit: report definitions/runs/artifacts, CSV/XLSX/PDF exporters, local/S3 storage, immutable audit events.
- Phase 12 — API/security: JWT, organization/site tenant context, Django-permission RBAC, v1 tenancy/catalog/device endpoints, OpenAPI.
- Phase 13 — collectors: generic adapter registry/runtime, SNMP, Modbus TCP, MQTT decoding/ingestion, trap processing.
- Phase 14 — hardening/observability: liveness/readiness, JSON logs, Prometheus, Nginx, PgBouncer config, production settings, runbooks.
