# Project state

Worktree checkpoint on `feature/refactoring` at `0b178d9` (generated metadata
hygiene). The owner's local .gitignore edit is preserved. Git staging failed
because the execution sandbox could not create .git/index.lock. Scoped host
commit commands are in HANDOFF.

## Owner-verified PostgreSQL checkpoint

The owner verified the healthy isolated PostgreSQL 17 / TimescaleDB database.
The PostgreSQL subset passed 10 tests with 42 deselected and three warnings in
32.23 seconds. The full run passed 52 tests and three subtests with one warning
in 42.78 seconds. Statement coverage was 74% (2,715 measured, 700 missed).
The lock, Ruff lint and format (185 files), Django checks, migration
autodetection, and diff check passed. Qualified behavior includes current
identity cases, tenant membership, explicit mapping, site action scopes, cycle
rejection and the prior tenancy upgrade. TEST_STRATEGY records the exact cases.

## Latest owner-host evidence

The latest clean owner run passed 83 tests and three subtests in 87.24 seconds
with 77% combined coverage (4,598 statements, 1,070 missed). No teardown or
targeted warning failures were reported. This qualified telemetry.0003,
the candidate BMS flow with the corrected streaming download, and concurrent
collector capacity. TEST_STRATEGY retains the 75-test clean run and the
intervening run with one streaming test failure.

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
HEAD remains `0b178d9`. HANDOFF contains the scoped commit sequence.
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

No additional primary routes are mounted. Git staging still fails on the
read-only index and Docker access is denied. Follow TEST_STRATEGY for the next
isolated PostgreSQL batch and HANDOFF for the reviewed commit sequence.

Current local verification passed 59 database-independent tests and three
subtests with 24 PostgreSQL cases deselected. Coverage was 53% (4,539
statements, 2,142 missed). Eight targeted SQLite smoke tests passed,
including the corrected BMS stream and subsequent forbidden request.
Ruff checked 238 files, lock verification resolved 67 packages, Django
checks passed, and migration autodetection found no changes.

## Primary release changes awaiting PostgreSQL

- The primary v1 URLconf serves the edge, BMS reads, workspace, and report
  route groups when their independent release switches are enabled. Each
  switch defaults off. The BMS and report tests use the primary router.
- Buffered edge data may use an acknowledged prior revision for the same
  continuously active assignment. Accepted timestamps must fall between that
  revision's acknowledgment and the next acknowledgment within the 72-hour
  window. Snapshot scope is compared against the locked device at ingestion.
- Vendor activation and renewal can use a trusted HTTPS endpoint through the
  platform command. Signed import, sequence checks and audit remain shared.
- No new Django migrations in this slice. Actual TimescaleDB hypertable
  conversion is blocked by historical tables' id-only primary keys.
