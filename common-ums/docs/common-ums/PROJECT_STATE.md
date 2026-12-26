# Project state

The qualified checkpoint on `feature/refactoring` is `57803cf`. The
owner's commit includes the qualified Timescale history, utility period APIs,
private report progress and the integration documentation. The Git index in
this execution environment is read-only.

## Current checkpoint (2026-12-26)

Stage D criteria are approved. The backpressure attribution and
infrastructure-failure gate is implemented and unit-tested: only
quota-attributed 429s count as backpressure, any 503 in Stage D is
unexpected, and container, worker, database, Redis or proxy failures (or
missing evidence) fail the run. Transfer package v3 is frozen as the
qualification candidate; packages `41785f0` and `dc963d3` are preserved.
Waiting for the dedicated Linux host. PERF-01 and Milestone B remain open.

## Checkpoint (2026-12-20)

The PERF-01 harness is complete for Linux execution (`3fcfd4b`):
- a 30-minute continuous sustained run, and runs of up to 2880 sweeps;
- a 500-device overload (2×) and recovery profile on one running stack;
- reconciliation of every offered observation against receipts and the
  database;
- per-phase measurements;
- a qualification image digest lock.

Validation so far is unit tests and static checks only. A new verified
transfer package is prepared; the 41785f0 package is preserved. PERF-01 and
Milestone B remain open until the Linux runs pass. See HANDOFF.

## Checkpoint (2026-12-17, night)

PERF-01 preflights failed (5.98 GiB free against 7–8 GiB), and a 50-device
smoke run was stopped by the launcher guard before load. No PERF-01
measurements exist.

`204e663` corrects the PERF-01 launcher: production default 4 × 2,
production memory limits, Linux memory guard and cleanup, and a sampler. It
also adds the recovery constraint, index and sequence comparison. Both are
unexecuted. The next action is the HANDOFF Linux procedure, which needs
owner approval to move the source. Milestone B is open.

## Checkpoint (2026-12-17, evening)

Backend `7ae8d02`, frontend `cffe9af`, vendor `55283ef`, collector `9fda14d`.
Qualified today at the current source:
- recovery and PITR (`cd845e6`);
- cross-Gunicorn admission (`ecb5ee8`);
- production with the rebuilt rollback image (`ecb5ee8`);
- browser-level Track E (`7ae8d02`).

Only PERF-01 remains open. Its preflight failed: 4.71 GiB was free, against
7–8 GiB needed. Milestone B is not closed. See MILESTONE_B_ACCEPTANCE_REPORT
and HANDOFF.

## Checkpoint (2026-12-14, suspended; superseded)

Heavyweight qualification is suspended by the owner. The workstation lacks
memory headroom, and the concurrent SecureVision AI development must not be
interrupted.

Repositories: backend `feature/refactoring` at the documentation checkpoint
after `b843585`; frontend `4f39f92`; vendor `55283ef`; collector `9fda14d`.

Qualified today:
- ordinary PostgreSQL regression (240 passed, 88%);
- mounted BMS and historical TimescaleDB;
- Track E service level;
- cross-process protocols;
- collector suite (61);
- browser suites (36 and 15);
- distributed (21/21 at `5767cee`);
- production deployment and distinct-release rollback (`7aea653`).

Implemented, **never executed, not qualified**: the cross-Gunicorn admission
harness (`67fa3a1`).

Not started: PERF-01 over HTTPS, recovery and PITR, and browser-level Track E.
Milestone B remains open.

Resume only after the owner confirms sufficient resources (7–8 GiB free) or
provides a dedicated qualification host. Follow HANDOFF "Resume sequence".

## Checkpoint (2026-12-17)

Browser Track E harness implemented (`7d63ad5`, frontend `8b7ce50`); recovery
coverage extended (`c0e2738`). Neither is executed. Recovery, cross-Gunicorn
admission, browser Track E and PERF-01 remain blocked on host memory: 3.1–4.7
GiB free against needs of 2.2–2.3 GiB over the 3 GiB floor. Milestone B
remains open. See HANDOFF.

## Checkpoint (2026-12-14, evening)

Distributed workers qualified at `5767cee` (21/21 phases). Production
deployment and the distinct-release rollback qualified at `7aea653`. PERF-01,
recovery and browser-level Track E are blocked on host memory: the production
stack plus the load needs about 7 GiB free, and 3.0 GiB is free with no
containers running. Milestone B remains open.

## Checkpoint (2026-12-14, later)

Backend `919674d`, frontend `4f39f92`, vendor `55283ef`, collector `9fda14d`.

Cross-process protocol qualification passed: 1 test in 180 s at backend
`a77a55a` with collector `9fda14d`. It found a collector defect, now fixed:
one refused assignment blocked every other one. The collector suite passes
61 tests.

Distributed is incomplete: ten phases passed before host memory pressure
stopped the run. Production deployment, PERF-01 HTTPS, recovery and
browser-level Track E have not started. They are blocked on host memory
(2.96 GiB free; an unrelated active project is running). Milestone B remains
open.

## Checkpoint (2026-12-14, earlier)

Database and service qualification at `473ade0` (vendor `55283ef`, collector
`214f699`):
- postgres stage: 240 passed, 5 skipped, 88% coverage;
- `bms-timescale`: 1 passed;
- `timescale`: 2 passed;
- Track E: 1 passed;
- the Linux 0600 check passed inside the postgres stage.

Browser evidence: the main app suite passed 36 with 24 skipped (frontend
`4f39f92`), and the vendor console passed 15. Still to run: the per-protocol
cross-process scenario, distributed, production deployment and rollback,
PERF-01, recovery, and browser-level Track E. See ACCEPTANCE_MATRIX.

## Current checkpoint (2026-12-13)

Protocol entitlements, non-BACnet endpoint publication, SNMP events, the
approved license continuity policy and read-only entitlement visibility are
implemented and qualified on focused PostgreSQL tests. See HANDOFF
"Checkpoint 2026-12-13" and ACCEPTANCE_MATRIX. Heavyweight qualification
stages have not been rerun at this source.

## Latest owner-host evidence

PostgreSQL 17.12 passed 92 tests and three subtests in 93.66 seconds
at 79% coverage (5,182 measured, 1,112 missed). Two dedicated tests on
actual TimescaleDB 2.32.1 hypertables passed in 46.23 seconds at 69%
(5,182 measured, 1,607 missed). The script exited 0 without reported
teardown or targeted warning failures. Coverage was measured separately.
TEST_STRATEGY records the exact qualified behavior and earlier checkpoints.

## Current implementation

- Stable primary key tie-breaker for paginated API ordering. The Location
  regression traverses pages and checks that tenant and site scope still apply.
- The identity concurrency test now explicitly closes each worker's Django
  database connection. The latest host batch passed both warning gates.
- OrganizationMembership now supports tenant, organization-unit and nested
  location scopes in addition to organization and site. API read and write
  paths consume one action-specific scope. Interactive and admin hierarchy
  updates reject parent moves pending an audited reparenting workflow.
- Worker tenant binding covers poll dispatch/claim, MQTT and traps, ingestion
  validation, notification channel ownership and scheduled report generation.
  New report artifact paths use tenant and report run UUIDs.
- Implemented a pure module/feature registry validator. Persistent configuration,
  admin and authorized APIs remain downstream of authorization qualification.

Additional worktree slices:

- Persistent capability catalog and tenant selections with serialized writes,
  dependency validation, platform administration and audits.
- BACnet/IP controller and point schema with offline, tenant-scoped inventory import.
  BACnet models now load from the standard device models module.
- Interactive report permissions rechecked at execution, validated parameters,
  audited local download and private storage settings. The owner qualified the previous candidate URLs.
- Ed25519 verification, installation identity and transactional, audited
  import with per-tenant sequence rollback protection. Signed offline exchange and HTTPS transport are implemented. Continuity
  policy integration and the status API remain pending.
- Telemetry counts persisted rows and ignores duplicates when updating latest
  values. Same-device ingestion serializes writes and handles older observations.

## Work included in the 83-test checkpoint

- Mounted platform-admin capability configuration on the v1 router with a
  bounded request schema. The owner tested this route through the primary URLconf.
- Workspace revisions persist validated navigation and dashboard definitions.
  Candidate workspace routes filter hierarchy choices and metadata by grants.
  Widget data reuses entitled telemetry reads.
- Telemetry now records observation-time organization, site and location
  UUIDs. BMS reads require recorded ownership to match the currently authorized
  device scope. Existing rows without provenance are excluded. Previously
  published BACnet controllers reject location changes at republication.
- BMS device history report validates device/metric ownership and time range.
  Report creation, generation and download enforce applicable report and
  telemetry rights. CSV and XLSX exporters neutralize formula-like strings.
- Extended the synthetic scenario with navigation, dashboard/widget reads,
  report generation and authorized download, and prior-location data denial.
  The owner originally tested the flow in the qualification URLconf.
- Added workspace.0001 and telemetry.0002. The latter adds nullable provenance
  without backfilling ownership or changing operational retention.

Docker socket access remains denied. Staging fails on the read-only Git index.
HANDOFF contains the scoped commit sequence for the changes after `57803cf`.
Operational migrations and mappings remain unapplied.

## Streaming fix and extensions qualified by the owner

- Corrected the streaming test lifecycle without muting warnings or altering
  production download or connection handling.
- Added telemetry.0003 to record tenant UUIDs alongside existing organization,
  site and location provenance. New edge observations must fall within their
  acknowledged revision's publication window. Unverifiable legacy rows
  remain excluded from scoped reads.
- Added platform-admin offline license enrollment/renewal export, signed
  import and local status tooling. Vendor continuity policy remains gated.
- Implemented the environmental workspace template and a bounded,
  entitlement-checked cumulative utility calculation with explicit quality,
  boundary, gap and rollover behavior.
- Added a PostgreSQL concurrent collector capacity test using the tenant row
  lock and two independent worker sessions.

## Current release and equipment work

- Owner onboarding and equipment acceptance passed on PostgreSQL 17.12
  (94 tests, three subtests, 80%, 68.97 seconds). BMS onboarding also passed
  on actual TimescaleDB 2.32.1 hypertables (one test, 71%, 21.42 seconds).
  The focused coverage build reported one unimported-collector warning.
- Milestone A is closed at the owner commit `4642582`. It includes the
  expanded BMS onboarding and frozen contracts, plus the already qualified
  equipment roles and trends. Operational deployment and live integration
  remain separate. All release switches default off.
- The same commit includes the first Milestone B slice. The owner's
  post-commit PostgreSQL 17.12 run passed 104 cases and three subtests with
  81% statement coverage in 57.47 seconds, exit 0. Qualification covers
  equipment and utility catalogs, commissioning for Modbus TCP, SNMP polling
  and MQTT, equipment-role analytics, and role-bound dashboard publication.
- The 96-case PostgreSQL run for equipment roles and trends passed before the
  commit. The earlier mounted BMS and dedicated TimescaleDB runs remain
  authoritative for their scopes. See [test evidence](TEST_STRATEGY.md).

The owner qualified the RTU, authenticated event processing and utility
rollup working tree, then combined it with the indicator and operations
scope in `05f9e55`. The combined scope passed 118 ordinary PostgreSQL
tests and three subtests at 83%, plus the focused mounted BMS workflow on
TimescaleDB 2.32.1. Milestone A remains closed at `4642582`.
See [test evidence](TEST_STRATEGY.md) and the [execution protocol](IMPLEMENTATION_ROADMAP.md).

## ESG and operations candidate

Commit `1f25cf8` contains all 68 reviewed candidate paths. It adds scoped
ESG inventories, utility and ESG dashboards, measurement monitors,
reliable notification routing and delivery, time-based maintenance, and
new private report sources. See the
[candidate implementation](ESG_AND_OPERATIONS_CANDIDATE.md).
Windows qualification uses the PowerShell launcher and Linux Docker
runner. Milestone B remains open. See [test evidence](TEST_STRATEGY.md)
and [handoff](HANDOFF.md).

The alert and scheduler follow-up adds complementary numeric comparisons,
commissioned SNMPv3 recovery, concurrent trigger serialization, notification
cooldown and protection against late poll results. The `alerts.0005`
migration adds the optional clear-event OID. The task register tracks
derived-indicator alerts, distributed execution and the other open
Milestone B requirements.

## Derived-indicator alert worktree

This worktree adds audited configuration, active formula/source authorization,
a persisted evaluation identity and cadence, due-rule row-lock claims, and
Celery Beat dispatch after commit. It checks freshness and quality, rejects
incomplete inputs, enforces contiguous result periods for duration, uses
operator hysteresis, preserves incident history, and revalidates source grants
on every evaluation. `alerts.0006` and `alerts.0007` are additive migrations.
The focused PostgreSQL alert test and full ordinary regression passed. The
latest ordinary run passed 129 cases and three subtests, at 85.77% measured
statement coverage (9,593 statements, 1,365 missed), PostgreSQL 17.12, in
319.25 seconds. Two TimescaleDB cases were deselected. Ruff lint and format
checks and the locked dependency check passed. This checkpoint does not qualify
actual distributed Celery/Redis workers, runtime maintenance, final provider
receipts, or the full Milestone B release criteria.
## Runtime maintenance and provider receipts

The ongoing Gate 1 work adds `maintenance.0002_runtime_maintenance` and
`notifications.0006_provider_delivery_receipts`. Focused runtime maintenance
qualification passed. The PostgreSQL regression for that checkpoint passed 131 tests
and three subtests, with two TimescaleDB tests deselected, at 86% coverage in
463.07 seconds. The focused fake-provider receipt test also passed. See
[`RUNTIME_MAINTENANCE_AND_PROVIDER_RECEIPTS.md`](RUNTIME_MAINTENANCE_AND_PROVIDER_RECEIPTS.md).
The implementation is checkpointed on `feature/refactoring` at `ed3db19`.
The owner subsequently applied the pending development migrations. The schema
gate and sampled scheduler dispatch recovered. The cause of the original
missing relation remains unknown.

## Gate 1 and Gate 2 acceptance

`e63cbfc` qualified report scheduling, operational query definitions and
interactive derived incidents. The next source changes add timestamped
commissioned SNMP observations, complete scoped operational totals for
alerts and work orders, explicit inbox lower bounds, and equipment service
history reports. See the handoff for the applicable qualification.

Gate 1 still requires a complete accounting of approved protocol-event
mappings. Gate 2 still requires the remaining dashboard catalog and reports,
unified onboarding, and both end-to-end customer acceptance scenarios. The
focused mounted BMS regression remains a narrower acceptance test.

The current template builders cover environmental, generic utility, and
equipment workspaces. The analytics registry also handles published utility
rollups, indicator and ESG widgets. Equipment runtime, efficiency and
intensity have authorized calculation services but still need full workspace
bindings and template qualification.

## Equipment analytics widgets

The workspace now publishes `equipment_analytics_dashboards` backed by the
qualified runtime, efficiency, intensity, readiness and freshness services.
See [test evidence](TEST_STRATEGY.md#equipment-analytics-dashboard-qualification).
Gate 2 still requires the remaining dashboard handlers, the reusable
template catalog, report handlers, unified onboarding and both synthetic
customer scenarios.

## Dashboard template catalog

All 19 approved dashboard templates are implemented as versioned builders over
the existing dashboard groups and are PostgreSQL-qualified (see
[test evidence](TEST_STRATEGY.md#dashboard-template-catalog-qualification)).
NAV-01 is PostgreSQL-qualified. DASH-01 remains open for trend, comparison
and recent-event handlers. Gate 2 additionally requires the remaining report
handlers, unified onboarding and both synthetic customer scenarios.

## Onboarding activation and customer scenarios

Unified onboarding now has a complete configure phase and a separate explicit
activation phase. Synthetic customers A (BMS) and B (utility) are qualified
end to end through manifests (see
[test evidence](TEST_STRATEGY.md#onboarding-activation-and-synthetic-customer-acceptance)).
Gate 2 remains open only for the DASH-01 comparison widgets. Gate 3 (distributed
workers) and Gate 4 (performance, recovery, deployment) are next.

## Status on 2026-12-01 (Gate 3 and Gate 4 qualification)

- **Gate 3:**
  - distributed run 8 passed every phase (`c3c172c`);
  - ordinary PostgreSQL regression: 144 passed, 87% coverage (`c3c172c`);
  - BMS and historical TimescaleDB stages passed;
  - migration upgrade acceptance passed (`72c9a2e`);
  - OpenAPI identical to the frozen 1.14 contract.

  Technically complete pending owner review of the record in
  GATE_ACCEPTANCE.md.
- **Gate 4:**
  - backup and recovery qualified on the disposable stack;
  - the reference workload was sustained at the service level after an
    ingestion performance fix.

  Open items:
  - full regression of that fix;
  - production stack execution (`scripts/qualify_production.ps1`);
  - a production-hardware soak;
  - the production WAL storage decision.
- Milestone B remains open.

On 2026-12-03 the workstation resource check deferred heavyweight stages.
The current release scope still requires full ingestion regression,
affected TimescaleDB and worker checks, production stack acceptance and
measured HTTPS throughput. The documented Gate 1–3 records remain
recommendations for owner review.

Release execution at `78354d2` passed ordinary and TimescaleDB regression
and the disposable production stack with distinct application rollback.
The distributed collection phase passed but the overall run timed out
waiting for report burst completion. The earlier full run remains
historical evidence. See TEST_STRATEGY and GATE_ACCEPTANCE for results.

UI-05 tenant discovery is a candidate. `GET /api/v1/auth/me/tenants/` sits
behind a default-off switch. The focused PostgreSQL tests passed, and the
additive OpenAPI v1.16.0-rc.1 candidate was generated. Milestone B remains
open.

UI-07 operations feeds are a candidate. `GET /api/v1/alerts/feed/` and
`GET /api/v1/maintenance/work-orders/feed/` (OpenAPI v1.18.0-rc.1, default
off) list authorized rows across the selected scope through the same
authorization as operational widgets. Report artifact storage keys are now
POSIX on every host. An isolated UI-04 qualification harness (settings
module and synthetic seed) supports real-backend browser qualification.

Discovery APIs are a candidate (OpenAPI v1.19.0-rc.1, `DISCOVERY_API_ENABLED`,
default off):

- `GET /api/v1/auth/me/workspaces/` returns the accessible workspace tree
  without any resource-view permission (UI-05/UI-08).
- `GET /api/v1/metric-bindings/` lists readable dashboard measurements.
- `GET /api/v1/reports/definitions/` and `GET /api/v1/reports/runs/mine/`
  cover report definition discovery and the caller's own history.
- `GET /api/v1/search/` is a bounded, grant-scoped search.
- `GET /api/v1/workspace/utility-dashboards/` (v1.19.0-rc.2, UI-12) maps
  catalog utilities to published utility dashboards by template
  declaration, under navigation authorization.

Electrical topology is a candidate (OpenAPI v1.20.0-rc.1,
`ELECTRICAL_TOPOLOGY_API_ENABLED`, default off; migration
`configuration/0006`):

- Each site declares its own acyclic single-line graph, configured by
  platform administrators. No site layout is built in.
- States and readings come only from configured measurements, through
  `read_bms`, with an explicit status whenever a value is missing.
- Not applied to any operational database.

Tenant organization administration is a candidate (OpenAPI v1.21.0-rc.1,
`TENANT_ADMIN_API_ENABLED`, default off). It covers roles, memberships,
the audit trail and organization settings under organization-wide grants,
with no escalation, no self-change, fail-closed revocation and audited
changes. User accounts are not created through it.

Qualification so far:

- On 2026-12-07 the full ordinary `postgres` stage passed at `f7fb1ec`:
  175 passed and 3 skipped (Redis-only), with 87% coverage.
- The focused `bms-timescale` stage passed (1 test).
- `qualify_distributed.ps1` and `qualify_production.ps1` did not run. The
  default production project name is held by an idle 2026-12-03 stack from
  the pre-move path (`Desktop\common-ums`) that this session did not
  create. A second instance would drop free memory below the 3 GiB floor.

Utility-to-dashboard mapping (UI-12), electrical topology (UI-13) and
tenant administration (UI-14) are implemented behind default-off switches.
The `postgres` stage passed at `265badc`. Browser runs passed in production mode on 2026-12-13; see TEST_STRATEGY.

Track E (TRK-E01) passed one test in 37 seconds at backend `49a9551`,
licensing authority `e07ebb7`, and collector `aa3856c`. Evidence covers
the vendor queue, signed import, real BACnet simulator reads, backend
ingestion over HTTPS with Redis enforcement, tenant reads and collector
revocation. Browser acceptance is open. Backend `9b3a5c2` subsequently
deprecated the old `--sync` path behind a default-off gate. See TEST_STRATEGY
for the tested snapshot and runtime memory requirement.

Tenant invitations extend the existing tenant administration with a
default-off API, migration `organizations/0005`, assignable role discovery,
audited invitations and token-based activation. The focused native
PostgreSQL 17.11 run passed 15 tests across invitations and tenant
administration, including an additive migration reversal and reapply.
The frozen v1.21 contract is preserved by the strict, additive
v1.22.0-rc.1 candidate. Milestone B remains open.

LIC-A04 trust snapshots add a pinned Ed25519 trust root, per-installation
and tenant sequence and license-signer inventory, explicit scoped
revocation and reinstatement, online synchronization and offline import.
Focused PostgreSQL licensing regression passed 17 tests. Grace is a
configurable status. Effective capabilities in grace remain subject to
the owner decision described in LICENSING_ARCHITECTURE.

Report rollup discovery uses the organization report grant and checks
every published plan's sources using the report executor's authorization.
OpenAPI v1.23.0-rc.1 is additive.
