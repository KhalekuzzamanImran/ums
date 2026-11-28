# API release inventory

Paths are relative to `/api/v1/`. The clean owner run qualified the previous
candidate router and the primary capability endpoint. Current primary routes
below have route resolution, default-off and OpenAPI tests. The expanded
primary acceptance scenario still needs isolated PostgreSQL evidence.

| Surface | Router and qualification | Release requirements |
| --- | --- | --- |
| Existing authentication, catalog, organization, site, location and device APIs | Primary v1. Prior isolated PostgreSQL cases passed | Operational tenant mapping and client context headers |
| `PUT capabilities/tenants/<tenant UUID>/` | Primary v1. Platform authentication, mutation validation and schema tested. Owner run passed | Platform administration and audit operations |
| `GET edge/v1/<collector UUID>/configuration/`, `POST .../acknowledgment/`, `POST .../heartbeat/`, `POST .../batches/` | Prior candidates PostgreSQL-qualified. Primary v1 behind `EDGE_API_ENABLED` | Mounted PostgreSQL batch, continuity decisions, credential provisioning, TLS ingress, per-machine limits and operational replay qualification |
| `GET bms/devices/<device UUID>/<latest or history>/` | Prior candidate PostgreSQL-qualified. Primary v1 behind `BMS_TELEMETRY_API_ENABLED` | Mounted PostgreSQL batch and historic hypertable qualification. History requires one metric, a range up to 31 days and a limit up to 500 |
| `GET workspace/navigation/`, `workspace/options/`, `workspace/dashboards/`, `workspace/dashboards/<dashboard>/widgets/<widget>/` | Prior candidates PostgreSQL-qualified in BMS scenario. Primary v1 behind `WORKSPACE_API_ENABLED` | Mounted PostgreSQL batch. Editing and publication remain platform commands. Wider dashboard types and role assignment remain |
| `POST reports/runs/`, `GET reports/artifacts/<artifact UUID>/` | Prior candidates PostgreSQL-qualified. Primary v1 behind `REPORT_API_ENABLED` | Mounted PostgreSQL batch. Shared private storage and authorized worker setup. Local download only |
| BACnet controller, point and inventory administration | Platform admin and offline inventory import | HTTP validation, auditing and ownership qualification |
| Edge registration, revision publication, credential rotation/revocation | Platform services and synthetic qualification | Administrative API, concurrent device capacity and audit review |
| Licensing status, activation and renewal | Platform commands, with signed offline exchange and mocked HTTPS transport | License status and administration API, authenticated revocation, trust rotation operations and vendor-approved continuity |
| Utility analytics | Authorized bounded cumulative counter service | Route, persistent metric policies and coverage across utility semantics |

Interactive routes use JWT, tenant and organization headers and scoped action
permissions. Machine routes require HTTPS and `Authorization: Edge <token>`.
The four new release switches default off. OpenAPI describes the wired paths.
