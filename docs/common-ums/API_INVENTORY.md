# API release inventory

Paths are relative to `/api/v1/`. The isolated owner run qualified the four
primary route groups against ordinary PostgreSQL tables on the source now
committed as `a0871bc`. It exercised default-off behavior and OpenAPI.
Live infrastructure and the new historical migration have separate gates.

| Surface | Evidence | Release requirement |
| --- | --- | --- |
| Existing authentication, catalog, organization, site, location and device APIs | Primary v1. Prior PostgreSQL cases passed | Operational tenant mapping and context headers |
| `PUT capabilities/tenants/<tenant UUID>/` | Platform authentication, mutation validation and schema owner-qualified | Platform administration and audit operations |
| `GET edge/v1/<collector UUID>/configuration/`, `POST .../acknowledgment/`, `POST .../heartbeat/`, `POST .../batches/` | `EDGE_API_ENABLED`. Primary PostgreSQL flow passed TLS, machine auth, receipts, replay, rotation and revocation | Actual hypertables, continuity decisions, credential provisioning, ingress quotas and operational replay |
| `GET bms/devices/<device UUID>/<latest or history>/` | `BMS_TELEMETRY_API_ENABLED`. Primary PostgreSQL scoped reads passed | Actual hypertables for Timescale deployments. History requires a metric, at most 31 days and a limit up to 500 |
| `GET workspace/navigation/`, `workspace/options/`, `workspace/dashboards/`, `workspace/dashboards/<dashboard>/widgets/<widget>/` | `WORKSPACE_API_ENABLED`. Primary PostgreSQL hierarchy, navigation and scoped widget reads passed | Eligible on the qualified relational stack. Publishing remains a platform command. Wider dashboard types and role assignments remain |
| `POST reports/runs/`, `GET reports/artifacts/<artifact UUID>/` | `REPORT_API_ENABLED`. Primary PostgreSQL request, execution, download and revoked permissions passed at `a0871bc` | Eligible at `a0871bc` for the relational and local-storage workflow with private shared storage and authorized workers |
| `GET reports/runs/<run UUID>/` | Requester-owned run status and authorized private artifact UUID | Included in the expanded primary BMS acceptance scenario. Host database qualification pending |
| `GET licenses/tenants/<tenant UUID>/status/` | `LICENSE_STATUS_API_ENABLED`. Platform-only, schema and default-off checks passed locally | PostgreSQL route regression, revocation evidence, trust rotation operations and vendor continuity |
| `GET analytics/devices/<device UUID>/consumption/`, `.../production/`, `.../peak-demand/`, and `.../interval-demand/` | `UTILITY_ANALYTICS_API_ENABLED`. Bounded consumption, production, observed peak, and interval demand | PostgreSQL and Timescale acceptance. Comparisons, efficiency and derived metrics remain |
| BACnet controller, point and inventory administration | Platform admin and offline inventory import | HTTP validation, auditing and ownership qualification |
| Edge registration, revision publication, credential rotation/revocation | Platform services and synthetic qualification | Administrative API, concurrent device capacity and audit review |

All six switches default off. The following is a release configuration for a
reviewed deployment of the **qualified relational workflow at `a0871bc`**,
after private storage, workers, tenant mapping and operational prerequisites
are verified. Timescale installations need the schema and conversion gate
before enabling dependent groups. No operational setting was applied.

```dotenv
EDGE_API_ENABLED=false
BMS_TELEMETRY_API_ENABLED=false
WORKSPACE_API_ENABLED=true
REPORT_API_ENABLED=true
```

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
