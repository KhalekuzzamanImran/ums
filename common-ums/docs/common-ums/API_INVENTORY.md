# API release inventory

Paths are relative to `/api/v1/`. The mounted BMS workflow passed on both
storage configurations at `57803cf`. The subsequent owner runs also passed
expanded offline commissioning and equipment inventory acceptance. The
onboarding release is recorded in the owner-qualified commit `4642582`.

| Surface | Evidence | Release requirement |
| --- | --- | --- |
| Existing authentication, catalog, organization, site, location and device APIs | Primary v1, qualified on ordinary PostgreSQL | Operational tenant mapping and context headers |
| `PUT capabilities/tenants/<tenant UUID>/` | Platform authentication and mutation qualified | Platform administration |
| `GET edge/v1/<collector UUID>/configuration/`, `POST .../acknowledgment/`, `POST .../heartbeat/`, `POST .../batches/` | `EDGE_API_ENABLED`. Mounted flow passed on both storage configurations, including rotation, revocation and replay | Operational continuity, credential provisioning, ingress quotas and replay controls |
| `GET bms/devices/<device UUID>/<latest or history>/` | `BMS_TELEMETRY_API_ENABLED`. Mounted scoped reads passed on both configurations | Mapping and Timescale migration approval. History requires a metric, a range of at most 31 days and a limit of at most 500 |
| `GET workspace/navigation/`, `workspace/options/`, `workspace/dashboards/`, `workspace/dashboards/<dashboard>/widgets/<widget>/` | `WORKSPACE_API_ENABLED`. Mounted BMS workspace visibility and data passed on both configurations | Reviewed workspace publication. Utility widgets exercised in the ordinary suite |
| `POST reports/runs/`, `GET reports/runs/<run UUID>/`, `GET reports/artifacts/<artifact UUID>/` | `REPORT_API_ENABLED`. Mounted BMS request, progress, private download and its denial paths passed on both configurations | Private shared storage and authorized workers |
| `GET licenses/tenants/<tenant UUID>/status/` | `LICENSE_STATUS_API_ENABLED`. Platform authorization and status schema qualified on ordinary PostgreSQL | Vendor revocation and continuity rules remain separate |
| `GET analytics/devices/<device UUID>/consumption/`, `.../production/`, `.../peak-demand/`, and `.../interval-demand/` | `UTILITY_ANALYTICS_API_ENABLED`. Scoped period logic and mounted API qualified on ordinary PostgreSQL | Comparisons, efficiency, derived metrics and separate Timescale analytics acceptance remain |
| `GET equipment/assets/<asset UUID>/` | `EQUIPMENT_API_ENABLED`. Detail includes scoped system, utility, template and collection references | `configuration.0003` and the detail route passed ordinary PostgreSQL |
| `GET equipment/assets/<asset UUID>/roles/` | Independently scoped measurement devices, roles and canonical units | Passed ordinary PostgreSQL with `configuration.0004` |
| `GET analytics/devices/<device UUID>/consumption-trend/` and `.../production-trend/` | Uses the existing utility feature, action and scope gates for a bounded per-device series | Passed ordinary PostgreSQL |
| BACnet controller and edge administration | Platform command manifests and audited collector operations | Commissioning and owner-only credential handling passed on actual hypertables |
| `GET equipment/assets/<asset UUID>/analytics/{period,intensity,energy-efficiency,runtime}/` | Both equipment and utility analytics switches. Owner-qualified at `4642582` | Each input separately requires feature, action and device scope |
| `GET analytics/rollups/<revision UUID>/` and `.../trend/` | Utility analytics switch. Passed owner PostgreSQL qualification in the working tree | Scoped metering plan and independent authorization for all measurements |

All seven switches default off. This is the candidate configuration for the
qualified BMS workflows on TimescaleDB, after the prerequisites in
[ROLLOUT](ROLLOUT.md) and operational approvals are satisfied. It has not been applied.

```dotenv
EDGE_API_ENABLED=true
BMS_TELEMETRY_API_ENABLED=true
WORKSPACE_API_ENABLED=true
REPORT_API_ENABLED=true
LICENSE_STATUS_API_ENABLED=false
UTILITY_ANALYTICS_API_ENABLED=false
EQUIPMENT_API_ENABLED=false
```

The qualified commissioning contract is frozen as
[OpenAPI v1 for BMS onboarding](openapi/v1-bms-onboarding-qualified.yaml).
It adds equipment detail to the preserved
[OpenAPI v1 at `57803cf`](openapi/v1-57803cf.yaml).
The [equipment roles and trends schema](openapi/v1-roles-trends-qualified.yaml)
adds the ordinary PostgreSQL-qualified roles and trend routes. The BMS
release selection above still enables the four groups covered by the
mounted hypertable acceptance.

Interactive resource routes use JWT, tenant and organization headers, and
scoped action permissions. Machine routes require HTTPS and
`Authorization: Edge <token>`. Status requires an active platform superuser.
It returns tenant UUID, a local license state, and vendor connectivity as
`UNKNOWN` or `UNCONFIGURED`. A status request makes no vendor call.

Utility period endpoints accept `metric` (device-model measurement UUID),
`start` and `end` (timestamps with offsets). The measurement needs an active
canonical unit and a platform-configured policy on `DeviceModelMetric.metadata`.

| Handler | Semantic | Policy |
| --- | --- | --- |
| Cumulative consumption | `COUNTER` | `counter.max_gap_seconds` and optional decimal-string `modulus` and `wrap_band`. Both period boundaries need a reading. |
| Incremental consumption | `INCREMENTAL` | `incremental.interval_seconds`. Exactly one end-labeled increment must exist for each interval in `(start, end]`. |
| Production | `COUNTER` or `INCREMENTAL` | Set `utility_role` to `production` and configure the matching counter or incremental policy. Consumption excludes production bindings. |
| Observed peak demand | `GAUGE` | `peak_demand.max_gap_seconds`. The maximum is the highest recorded sample in a covered period with both boundaries. |
| Interval demand | `INCREMENTAL` | `interval_demand.interval_seconds` must match the incremental cadence. Use active energy units `wh`, `kwh`, or `mwh` with dimension `energy`. The maximum UTC-aligned interval-average is returned in kW. |

Policy intervals are 1–86,400 seconds. Period and result caps are 31 days
and 5,000 readings. Responses include a decimal quantity or null, unit,
completeness, and rollover count. Missing, invalid or duplicate evidence
does not become a zero quantity. Consumption requires `utility.consumption`
and the other routes require `utility.production`, `utility.peak_demand`
or `utility.interval_demand` as appropriate. All require tenant context,
device scope, and telemetry history permission. Utility widgets use the
same response schema and require `start` and `end`. They also require both
the workspace and utility switches.

See the [frontend integration contract](FRONTEND_INTEGRATION_CONTRACT.md) for session, workspace and private reporting flows.

Trends take the same time and measurement parameters as the total routes,
plus `bucket_hours`. Use an exact whole number of fixed-duration buckets,
with up to 62 buckets, 31 days and 5,000 source readings. Each bucket returns
its own completeness, quantity and rollover count. Counters share the
boundary sample across adjacent buckets. Incremental readings contribute
only to their ending bucket. Responses identify the measurement and method.

[Rollup and protocol commissioning candidate](PROTOCOL_AND_ROLLUP_CANDIDATE.md)

The [ESG and operations candidate](ESG_AND_OPERATIONS_CANDIDATE.md) adds
emissions histories, aggregate dashboards, scoped alert occurrences, a
recipient inbox and work orders. Default-off switches and source-specific
permissions apply. See the
[OpenAPI v1.3.0-rc.1 candidate](openapi/v1.3.0-rc.1-esg-operations.yaml).
The authenticated provider receipt callback is added in the strictly validated
[OpenAPI v1.4.0-rc.1 candidate](openapi/v1.4.0-rc.1-provider-receipts.yaml).

The operations dashboard API lists visible widgets at
`GET /api/v1/workspace/operations-dashboards/` and reads a widget at
`GET /api/v1/workspace/operations-dashboards/{dashboard}/widgets/{widget}/`.
Both routes require the workspace release switch and normal tenant and
organization context. [OpenAPI v1.5.0-rc.1](openapi/v1.5.0-rc.1-operations-dashboards.yaml).

Scheduled reports use `POST /api/v1/reports/schedules/`,
`POST /api/v1/reports/schedules/{schedule_id}/activation/`, and
`GET /api/v1/reports/schedules/{schedule_id}/runs/`. The existing progress
and artifact routes also serve scheduled runs to their execution owner.
[OpenAPI v1.6.0-rc.1](openapi/v1.6.0-rc.1-report-schedules.yaml).

Derived incidents are available at `GET /api/v1/alerts/derived/{alert_id}/`,
with acknowledgment and resolution through `POST` on the same route.
`GET /api/v1/alerts/derived/{alert_id}/events/` returns bounded occurrence
history subject to current authorization of the recorded indicator sources.
[OpenAPI v1.7.0-rc.1](openapi/v1.7.0-rc.1-derived-incidents.yaml).

Operations unread widgets return an optional `complete` flag. A false
value identifies a lower bound. Existing request paths and fields retain
their shape. [OpenAPI v1.8.0-rc.1](openapi/v1.8.0-rc.1-dashboard-completeness.yaml).

Equipment analytics widgets are listed at
`GET /api/v1/workspace/equipment-analytics-dashboards/` and read at
`GET /api/v1/workspace/equipment-analytics-dashboards/{dashboard}/widgets/{widget}/`
with optional offset-aware `start` and `end` (required for period kinds,
at most 31 days). Both require the workspace and equipment release switches.
Period and ratio kinds also require the utility analytics switch; freshness
also requires the BMS telemetry switch.
[OpenAPI v1.9.0-rc.1](openapi/v1.9.0-rc.1-equipment-analytics-dashboards.yaml).

Platform-superuser template administration:
`GET /api/v1/workspace/templates/` (catalog of 19 versioned templates),
`POST /api/v1/workspace/templates/preview/` and
`POST /api/v1/workspace/templates/apply/` with `organization`, `manifest` and
optional `publish` (default false). The command equivalent is
`configure_workspace_templates` with `--catalog`, `--preview`, default draft,
`--publish`, `--readiness` and `--history`.
[OpenAPI v1.10.0-rc.1](openapi/v1.10.0-rc.1-dashboard-templates.yaml).

Additional registered report sources use the existing report run, schedule,
progress and artifact routes (no new paths):

| Handler key | Parameters | Rows |
| --- | --- | --- |
| `equipment.runtime_period.v1` | `asset`, `role`, `start`, `end`, optional integer `bucket_hours` | runtime seconds, availability percent and completeness per period or bucket |
| `equipment.ratio_period.v1` | `asset`, `metric` (`intensity` or `energy_efficiency`), `consumption_role`, `production_role`, `start`, `end`, optional `bucket_hours` | value, unit, completeness and input quantities; unavailable values are empty, never zero |
| `notifications.delivery_history.v1` | `start`, `end` (at most 500 deliveries) | schedule and send times, channel, event, status, provider state, attempts and alert UUID; recipient, subject and body are omitted |
| `maintenance.plan_schedule.v1` | `asset` | plan code, title, trigger, interval, next due date and runtime progress |

Site comparison and utility distribution are provided by
`utility.rollup_period.v1` (per-site and per-source rows with share
percentages). Each source re-authorizes the requester or scheduled execution
identity at request, generation and download time.

## Tenant discovery (v1.16.0-rc.1)

| Route | Method | Switch | Scope | Evidence |
| --- | --- | --- | --- | --- |
| `/api/v1/auth/me/tenants/` | GET | `TENANT_DISCOVERY_API_ENABLED` (default off) | Authenticated identity; current memberships only; no tenant header | `backend/tests/test_tenant_discovery.py` (10 PostgreSQL cases) |

| `/api/v1/workspace/revisions/` | GET, POST | `WORKSPACE_EDITOR_API_ENABLED` (default off) | Platform superuser + tenant membership, organization context; optimistic `base_version` (409) | `backend/tests/test_workspace_editor.py` (7 PostgreSQL cases) |
| `/api/v1/alerts/feed/` | GET | `OPERATIONS_FEED_API_ENABLED` + `ALERT_API_ENABLED` (default off) | Tenant membership, capability and grant-narrowed sites/locations via `authorized_operation_rows`; bounded 100 with exact total | `backend/tests/test_operations_feed.py` |
| `/api/v1/maintenance/work-orders/feed/` | GET | `OPERATIONS_FEED_API_ENABLED` + `MAINTENANCE_API_ENABLED` (default off) | Same authorization; ordered by due date | `backend/tests/test_operations_feed.py` |
| `/api/v1/auth/me/workspaces/` | GET | `DISCOVERY_API_ENABLED` (default off) | Current tenant membership (`X-Tenant-ID`); returns only organizations, units, sites and locations covered by current memberships; minimal fields; no resource-view permission required; grants nothing | `backend/tests/test_discovery.py` |
| `/api/v1/metric-bindings/` | GET | `DISCOVERY_API_ENABLED` | Organization scope; devices readable through the BMS telemetry feature and latest/history permissions; paginated 50; `site`, `location`, `device`, `value_type` and `q` filters | `backend/tests/test_discovery.py` |
| `/api/v1/reports/definitions/` | GET | `DISCOVERY_API_ENABLED` | Organization-wide `reports.add_reportrun` grant; organization and global active definitions with parameters | `backend/tests/test_discovery.py` |
| `/api/v1/reports/runs/mine/` | GET | `DISCOVERY_API_ENABLED` | Same grant; the caller's own 50 most recent runs and available artifact IDs (downloads stay re-authorized) | `backend/tests/test_discovery.py` |
| `/api/v1/search/` | GET | `DISCOVERY_API_ENABLED` | Organization scope; per-type view grant narrowed to granted sites and locations; at most 10 per type | `backend/tests/test_discovery.py` |
| `/api/v1/electrical/topology/` | GET | `ELECTRICAL_TOPOLOGY_API_ENABLED` (default off) | Site context required; `configuration.view_electricalnode` site grant and current tenant membership; readings and states through `read_bms` (feature, grant, scope, provenance) with explicit statuses (v1.20.0-rc.1) | `backend/tests/test_electrical_topology.py` |
| `/api/v1/electrical/topology/` | PUT | `ELECTRICAL_TOPOLOGY_API_ENABLED` | Platform superuser only; validated acyclic site topology; removed elements deactivated; audited | `backend/tests/test_electrical_topology.py` |
| `/api/v1/admin/permissions/`, `/api/v1/admin/roles/`, `/api/v1/admin/roles/{id}/` | GET, POST, PATCH | `TENANT_ADMIN_API_ENABLED` (default off) | Organization-wide `view_role`/`add_role`/`change_role`; roles limited to permissions the caller holds organization-wide in tenant-domain apps; system roles immutable; audited (v1.21.0-rc.1) | `backend/tests/test_tenant_admin.py` |
| `/api/v1/admin/memberships/`, `/{id}/`, `/{id}/revoke/` | GET, POST, PATCH, POST | `TENANT_ADMIN_API_ENABLED` | Organization-wide membership permissions; existing tenant members only; no self-change; no escalation; revocation ends validity (no deletion); audited | `backend/tests/test_tenant_admin.py` |
| `/api/v1/admin/audit/` | GET | `TENANT_ADMIN_API_ENABLED` | Organization-wide `audit.view_auditevent`; own organization only; no IP, user agent, changes or metadata; 50 per page, at most 200 pages | `backend/tests/test_tenant_admin.py` |
| `/api/v1/admin/organization/` | GET, PATCH | `TENANT_ADMIN_API_ENABLED` | Organization-wide `view_organization`/`change_organization`; name, description, IANA timezone; code immutable; audited | `backend/tests/test_tenant_admin.py` |
| `/api/v1/workspace/utility-dashboards/` | GET | `DISCOVERY_API_ENABLED` | Organization scope (site and location optional); active catalog utilities mapped to published template instances whose template declares the utility, filtered by workspace navigation authorization (v1.19.0-rc.2) | `backend/tests/test_discovery.py` |
