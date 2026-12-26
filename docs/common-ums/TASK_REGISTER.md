# Task Register

| ID | Task | Status | Evidence/dependency |
| --- | --- | --- | --- |
| ID-01 | Replace hardcoded test passwords and resolve Ruff S105 | Done | Generated test-only secret fixture; Ruff clean |
| ID-02 | Collect/run identity tests | Done | 14 identity tests pass |
| ID-03 | Run full suite and quality gates | Done | 31 tests; Ruff, format, lock, system check pass |
| ID-04 | Commit identity test checkpoint | Blocked | `.git/index` read-only |
| ID-05 | Generic sync/async manager and legacy migration path | Implemented; host-qualified in part | Manager and legacy migration reference preserved |
| ID-06 | Normalized email uniqueness and conflict guard | Host-qualified | Three PostgreSQL tests pass; historical identity upgrade and reversal still pending |
| ID-07 | Register custom email-based Django user admin | Implemented; integration check pending | Admin system check and form registration test pass |
| ID-08 | PostgreSQL identity uniqueness, migration preflight, and concurrency tests | Host-qualified | Three owner-run PostgreSQL identity cases passed |
| OPS-02 | Require provider confirmation and atomic delivery claim | Partial | Provider receipt required and claim atomic; the candidate adds bounded retry and lease recovery |
| TEN-01 | Independent Tenant schema and Organization ownership link | Host-qualified | Prior additive schema and upgrade passed |
| TEN-02 | Inventory existing organization ownership | Implemented; operational mapping pending | Inventory, UUID preview and audited apply command |
| TEN-03 | Tenant membership and organization access integration | Host-qualified | Tenant membership and lifecycle cases passed |
| TEN-04 | Tenant scoped ownership, querysets, FK constraints, API/admin enforcement | Partial | Organization/site grants host-qualified. Extended grants and worker checks await the next batch |
| AUTH-01 | Deny unknown actions/object-level scope | Partial; qualification pending | Action grants constrain both queries and write relationships. Admin is platform-only |
| CAP-01 | Module/feature registry | Partial | Persistent catalog and tenant configuration implemented. Primary platform configuration owner-qualified |
| LIC-01 | Signed client license/entitlements | Partial | Verified import, legacy compatibility and authenticated queue implemented. LIC-A04 adds signed trust and revocation, tested on isolated PostgreSQL. Production continuity and signing-root deployment remain open |
| NAV-01 | Dynamic navigation API | PostgreSQL-qualified | Capability-, license-, permission-, scope- and switch-filtered navigation. Template navigation items, route-less groups shown only with a visible child, and organization/site/location scopes qualified through the mounted router |
| EDGE-01 | Edge identity/config/health/batch APIs | Partial | Prior candidates owner-qualified. Primary machine routes wired. Primary PostgreSQL and buffered replay passed. Actual hypertables passed at `57803cf`. Expanded onboarding passed on hypertables. Milestone A closed at `4642582`. Operational gates remain |
| TEL-01 | Accurate idempotency and atomic latest values | Partial | Migration, persisted counts, latest rows and offline replay qualified at `57803cf` |
| DASH-01 | Configurable dashboards/widget registry | PostgreSQL-qualified | 19 versioned templates. Equipment single, trend and multi-asset comparison widgets; site comparison and utility distribution; operational counts, trends and recent events; indicator, rollup and ESG widgets. All handlers are authorized per source with null-not-zero completeness, and published and read through the mounted router |
| OPS-01 | Confirmed notification delivery | Partial | Authenticated, idempotent provider-neutral receipt contract and fake-provider receipt test added; vendor contract and distributed execution remain |
| QUAL-01 | Isolated PG/Timescale/security/load qualification | Ordinary and TimescaleDB qualified at `473ade0` | 2026-12-14: postgres stage 240 passed, 5 skipped, 88%; `bms-timescale` 1 passed; `timescale` 2 passed; Linux 0600 passed in the runner image. Earlier: PostgreSQL 17.12 passed 133 tests and three subtests at 85.81%; two TimescaleDB tests deselected. Mounted BMS passed on TimescaleDB 2.32.1. Distributed workers, load and recovery remain open |
| TRK-E02 | Cross-process per-protocol Track E (Modbus TCP, RTU over TCP, SNMPv3 poll and inform, MQTT) | Qualified 2026-12-14 | `test_track_e_protocols.py` 1 passed in 180 s at backend `a77a55a`, collector `9fda14d`. Loopback stand-ins and a disposable broker; physical serial excluded |
| EDGE-C07 | One refused assignment must not block other assignments' delivery | Done (collector `9fda14d`) | Found by TRK-E02. `tests/test_refusal.py` (5 cases, including credential refusal fail-closed); suite 61 OK |
| QUAL-03R | Distributed rerun at the current source | Qualified at `5767cee` (21/21 phases, uninterrupted); an earlier attempt was incomplete | 2026-12-14 at `a77a55a`: 10 phases passed, then the run was stopped by host memory pressure. Needs a full uninterrupted run with 5–6 GiB free |
| PROD-01R | Production deployment and distinct-release rollback at the current source | Qualified at `7aea653` | `qualify_production.ps1 -RollbackImage common-ums:release-d34f240`, 307 s, teardown 0 |
| PERF-01R | 500-device, five-collector HTTPS sustained load | Harness frozen (attribution fix on `dc963d3`); awaiting Linux execution | Stages: B production 4 × 2 (20 sweeps), C 4 × 5 comparison, D continuous 30 min normal + 5 min 2× overload + ≥ 10 min recovery + ≤ 10 min drain. Criteria approved 2026-12-20 (HANDOFF). Only quota-attributed 429s count as backpressure; infrastructure failures and missing evidence fail. 75 unit tests pass; nothing executed on a stack. The Gunicorn default decision awaits B and C results; the 24 h soak is not authorized |
| PERF-ATTR | Backpressure attribution and infrastructure-failure gate | Implemented, unit-tested | `benchmark_multicontroller_https.py` response classification; `perf01_infrastructure.py` (inspection, docker events with canaries, sanitized logs, worker PIDs, readiness); `qualify_production.ps1` integration. Fails closed on missing evidence. Stage E unaffected |
| IMG-LOCK | Qualification image digest lock | Recorded (`3fcfd4b`) | `infrastructure/qualification/image-lock.json`: index digests of the TimescaleDB, Redis, nginx, Mosquitto and uv images used on 2026-12-17 (linux/amd64 verified). The 2026-12-14 identities were not recorded. Production tags unchanged |
| ADM-01 | Cross-Gunicorn edge admission qualification | **Qualified** 2026-12-17 (`ecb5ee8`) | 7/7 scenarios, 692 s, 4 worker PIDs. Harness fixes: 5 threads in admission mode; lock holds in the database container. Evidence `2026-12-17-admission-ecb5ee8` |
| REC-01R | Backup, restore and PITR at the current source | **Qualified** 2026-12-17 (`cd845e6`), isolated scale | 121 tables identical, 22/22 classes, PITR RTO 14.31 s, post-target rows excluded. Production-size restore rate still unmeasured. Evidence `2026-12-17-recovery-cd845e6`. Constraint, index and sequence comparison added in `204e663`, not executed |
| TRK-E03 | Browser-level four-application Track E | **Qualified** 2026-12-17 (backend `7ae8d02`, frontend `cffe9af`) | 6/6 `@live`, replay, revocation, 1/1 `@withdrawn`; collector-originated telemetry only. Evidence `2026-12-17-track-e-browser-7ae8d02` |
| ROLLBACK-IMG | Rollback image rebuilt after Docker cleanup | **Requalified** 2026-12-17 (`ecb5ee8`) | Rollback `sha256:423aba92…` and candidate `sha256:f6e1a87a…` both ready 200. Evidence `2026-12-17-production-rollback-ecb5ee8` |
| QUAL-02 | PostgreSQL warning cleanup | Host-qualified | Latest run passed with warnings promoted to errors |
| UTIL-01 | Cumulative interval calculator | Partial | Scoped, bounded counter read and explicit quality and rollover handling. Counter calculation cases passed in the owner batch. Gated cumulative, incremental, production, observed peak and interval-demand APIs and utility period widgets qualified on PostgreSQL |
| EQUIP-01 | Equipment manifests and scoped inventory | Implemented | configuration.0003 and default-off detail API passed host PostgreSQL. Roles, trends and equipment analytics qualified at `4642582` |
| COMM-02 | RTU and event commissioning | Host-qualified at `05f9e55` | Serial RTU, RTU over TCP, SNMPv3 trap and advanced MQTT configuration. Trusted callback processing present. Field runtime and broker connectivity qualification remain |
| UTIL-02 | Published metering plans and distribution | Host-qualified at `05f9e55` | Owner passed scoped period, trend and authorization cases. |
| ESG-01 | Published and reproducible period inventories | PostgreSQL-qualified | Versioned factor snapshots, period results and ESG dashboard/report sources in `1f25cf8` |
| OPS-03 | Evaluate measurement and protocol-event alerts | Partial | Commissioned SNMP observations preserve observation time, endpoint and configuration revision, with ordered recovery and retained suppressed events. Additional approved event mappings and distributed qualification remain open |
| OPS-04 | Scoped routing, inbox and escalation | Partial | Scoped routes, preferences, inbox, provider-safe retries and claim recovery. Authenticated receipt contract has fake-provider coverage; vendor callback contract and distributed workers remain |
| MAINT-01 | Maintenance plans and work orders | Partial | Time and runtime triggers, counter baselines, scoped evaluation actor, checklist, corrective orders, assignment and maintenance windows. Runtime calendar/readiness and distributed qualification remain |
| SCHED-01 | Preserve poll watchdog outcomes | PostgreSQL-qualified with fake adapters | Recovery updates the run and attempt. Late results fail the current-attempt check before ingestion. Distributed worker restart evidence remains |
| OPS-05 | Derived-indicator alert evaluation | PostgreSQL-qualified | `alerts.0006`–`0007`, audited configuration command, periodic claim/dispatch and negative source-revocation test; no tenant-facing configuration API or distributed worker acceptance yet |
| OPS-07 | Derived incident interaction | PostgreSQL-qualified | Mounted detail, acknowledgment, resolution and occurrence history revalidate recorded sources. Broader protocol event handling remains under OPS-03 |
| RPT-01 | Authorized report schedules | PostgreSQL-qualified | `reports.0003_authorized_report_schedules` adds execution ownership, slot identity and relative periods. Mounted tests verify revocation before execution and after generation. Distributed worker acceptance remains open |
| MAINT-02 | Runtime-based maintenance | Focused and ordinary PostgreSQL-qualified | `maintenance.0002_runtime_maintenance`, audited preview/publication command, role-bound counter accumulation, freshness/quality/gap/reset safeguards, locked idempotent work-order creation and finish baseline reset |
| OPS-06 | Authenticated delivery receipts | Focused PostgreSQL-qualified | `notifications.0006_provider_delivery_receipts`, HMAC callback contract, bounded payload, duplicate/stale/conflicting receipt handling and audit; vendor-specific contract remains an external dependency |
| RPT-02 | Report source catalog | PostgreSQL-qualified | Equipment runtime/availability, equipment efficiency/intensity, notification delivery history (PII omitted) and maintenance plan sources added. Existing sources cover BMS history, indicators, rollups (including site comparison and distribution), emissions, alert history, work orders and equipment service history. CSV/XLSX/PDF contents and revocation on request and download are verified |
| ONB-01 | Unified configuration-driven onboarding | PostgreSQL-qualified | Configure phase covers tenant through workspace, plus license, collection, credentials references, protocols, BACnet, emissions, notifications with preferences and escalation, and report definitions. A separate activation phase covers edge, alerts, maintenance, schedules and deactivation, with preview rollback, idempotency, audit and acknowledgment status. Command and platform-admin API (OpenAPI 1.13.0-rc.1) |
| SCN-A | Synthetic BMS customer acceptance | PostgreSQL-qualified | `test_customer_scenarios.py` scenario A through manifests and the primary router; worker task bodies run in-process |
| SCN-B | Synthetic utility customer acceptance | PostgreSQL-qualified | `test_customer_scenarios.py` scenario B through manifests and the primary router; worker task bodies run in-process |
| QUAL-03 | Distributed Celery/Redis qualification (Gate 3) | Affected phases verified separately | Run 8 passed on `c3c172c`. At `78354d2`, late and valid poll checks passed in the main run and the failed throughput phase passed on focused rerun. A full uninterrupted release rerun remains open |
| QUAL-04 | Migration and upgrade acceptance | Qualified | `-Stage migration-upgrade` passed 3 tests on `72c9a2e`. All application tables are preserved across reversal and upgrade except the documented onboarding-evidence loss |
| QUAL-05 | Backup and recovery (Gate 4) | Qualified on the disposable stack | Recovery run 1 on `72c9a2e`: WAL archiving, base backup, PITR to target (RTO 20.15 s for 71 MB), logical restore, artifacts. Production WAL storage needs an owner decision |
| PERF-01 | Reference-workload performance (Gate 4) | HTTPS smoke passed, scale blocked | Earlier 500×80 service benchmark achieved 1,673 obs/s. The single-collector HTTPS smoke passed at `78354d2`. The 50-device attempt returned HTTP 429 during setup under the existing single-source throttle. Larger HTTPS loads and soak remain open |
| DEP-01 | Production Linux stack (Gate 4) | Disposable stack qualified | `78354d2` passed TLS, schema gating, scoped onboarding, worker startup, backup creation, restarts and distinct API image rollback. A separate smoke verified authenticated private artifact access across an API and worker restart |

The 2026-12-03 workstation check deferred DEP-01 and PERF-01 execution
at 1.75 GiB available memory. The HTTPS benchmark client requires a
commissioned synthetic collector fixture. QUAL-05 still requires
production WAL storage selection and a representative recovery drill.

## UI-05 tenant discovery (2026-12-07)

Status: candidate implemented, focused PostgreSQL tests passed. Route
`GET /api/v1/auth/me/tenants/` behind `TENANT_DISCOVERY_API_ENABLED`.
Next: include it in the next full ordinary `postgres` stage run.

## UI-06 workspace revision API (2026-12-07)

Status: candidate implemented, focused PostgreSQL tests passed.
`GET/POST /api/v1/workspace/revisions/` behind
`WORKSPACE_EDITOR_API_ENABLED`, with optimistic `base_version` conflicts.

## UI-07 operations feeds (2026-12-07)

Status: candidate implemented, focused PostgreSQL tests passed. Routes:
`GET /api/v1/alerts/feed/` and `GET /api/v1/maintenance/work-orders/feed/`
behind `OPERATIONS_FEED_API_ENABLED`, plus the alert or maintenance domain
switch. Report artifact storage keys are POSIX on every host. The UI-04
harness comprises `config/settings/ui_qualification.py` and
`scripts/seed_ui_qualification.py`.
Next: run the full ordinary `postgres` stage, which includes UI-05, UI-06
and UI-07.

## Discovery APIs (2026-12-07)

Status: candidate implemented. Focused PostgreSQL run: 24 passed
(`test_discovery.py`, `test_operations_feed.py` and `test_tenant_discovery.py`).

New file: `api/v1/discovery.py`, behind `DISCOVERY_API_ENABLED`.

| Route | Requirement |
| --- | --- |
| `auth/me/workspaces/` | UI-08 accessible workspace discovery |
| `metric-bindings/` | UI-09 measurement discovery |
| `reports/definitions/` and `reports/runs/mine/` | UI-10 report definitions and history |
| `search/` | UI-11 global search |
| `workspace/utility-dashboards/` | UI-12 utility-to-dashboard mapping (v1.19.0-rc.2) |
| `admin/...` (permissions, roles, memberships, audit, organization) | UI-14 tenant administration (v1.21.0-rc.1, `TENANT_ADMIN_API_ENABLED`) |
| `electrical/topology/` (GET, PUT) | UI-13 electrical topology (v1.20.0-rc.1, `ELECTRICAL_TOPOLOGY_API_ENABLED`, migration `configuration/0006`) |

Frontend integration of UI-08..UI-12 is committed in ums-platform-frontend.
UI-04 was rerun with `DISCOVERY_API_ENABLED` on a fresh `ums_ui_discovery`
database: 21 passed and 6 skipped (dev server). The seed no longer grants
the operator site-view.

Open:

- invitation creation and activation passed in the production-mode browser
  on 2026-12-13 (manual delivery). Production delivery provider selection
  is open;
- qualify report rollup revision selection against the production-built
  frontend and the additive v1.23.0-rc.1 backend contract;
- the distributed and production qualification stages (resource blocked);
- backend edge publication for SNMP, MQTT and Modbus RTU: blocked on the owner
  choosing the license feature code(s) for non-BACnet edge collection (only
  `bms.edge`, BACnet, exists). Engineering scope is recorded in the collector
  PROJECT_STATE (2026-12-13);
- rerun Track E (TRK-E01) on the release candidate and add the production
  browser. The service, BACnet and HTTPS run passed at backend `49a9551`.
  With a verified disposable Redis, run
  `UMS_QUALIFY_TRACK_E=1 EDGE_TEST_DISPOSABLE_REDIS_URL=redis://127.0.0.1:<port>/0`
  with `tests/test_track_e_integration.py`. Check for 3.40 GiB available
  after prerequisites, and keep at least 3 GiB available during execution;
- remove the deprecated `license_exchange --sync` once no installation
  enables `LICENSE_LEGACY_EXCHANGE_ENABLED` (decided 2026-12-07: queue
  workflow only).

## Protocol integration and continuity (2026-12-13)

| Task | Status | Evidence |
| --- | --- | --- |
| Protocol entitlements (`edge.modbus`, `edge.snmp`, `edge.snmp.events`, `edge.mqtt`) | Done (focused) | `f266072`, vendor `21f84c1` |
| Endpoint publication for Modbus, SNMP and MQTT; collector activation | Done (focused, in-process) | `f266072`, collector `a378911` |
| SNMP event submission | Done (focused) | `92af307`, collector `5870448` |
| License continuity enforcement | Done (focused) | `0555274` |
| Entitlement visibility, backend and frontend | Done (isolated browser) | `d34f240`, frontend `f6e0d85` |
| Vendor console browser: protocol selection, signing, review, revocation | Open | — |
| Full browser suite rerun (`ui04` tablet and mobile failures) | Open | — |
| Track E, cross-process protocol wire run, heavyweight backend stages | Blocked: Docker needs owner approval | — |
