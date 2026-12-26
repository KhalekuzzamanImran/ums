# Test strategy

The owner verified the isolated target and healthy container. The PostgreSQL
subset passed 10 tests with 42 deselected and 3 warnings in 32.23 seconds. The
complete coverage run passed 52 tests and 3 subtests with 1 warning in 42.78
seconds. Statement coverage was 74% (2,715 measured, 700 missed). Lock, Ruff
lint and format (185 files), Django checks, migration autodetection and diff
checks passed. The qualified PostgreSQL cases were:

- `test_membership_constraints_and_multiple_tenants`
- `test_membership_activation_is_audited_and_suspended_tenant_is_denied`
- `test_mapping_requires_complete_input_and_preserves_records`
- `test_tenant_context_requires_current_membership_and_mapped_organization`
- `test_action_grants_filter_reads_and_writes_by_site`
- `test_hierarchy_cycle_is_rejected`
- `test_database_constraint_rejects_case_and_space_variant_email`
- `test_migration_preflight_reports_conflicts_without_deleting_accounts`
- `test_concurrent_normalized_identity_creation_has_one_winner`
- `test_tenancy_upgrade_preserves_existing_identity_and_organization`

Location pagination lacked ordering. The ordering filter now applies a unique
primary key tie-breaker after scoping and filtering. The two psycopg warnings
are consistent with the two concurrency workers leaving healthy connections
open under Django's 60-second connection reuse setting. The migration test
uses the Django-managed connection and can surface those warnings during
garbage collection. Workers now close their own connections unconditionally.
The batch promotes paginator, resource and unraisable warnings to errors.
The latest 73-test owner run confirmed both warning fixes.

## 2026-12-26 attribution-fix validation (no stack started)

| Check | Result |
| --- | --- |
| `tests/test_perf01_harness.py` + `tests/test_perf01_attribution.py` | 75 passed (16 existing, 59 new): quota-attributed 429 (collector and tenant), unattributed 429 (below quota; wrong Retry-After), concurrency 429, malformed 429, missing response evidence, an admission 503 counted only in an explicitly expected scenario, proxy, unknown and malformed 503, criteria that infrastructure responses cannot satisfy, flaky-proxy retry with reconciliation, store-failure 503, legitimate backpressure with exact reconciliation, container OOM, restart, stop, health loss, replacement and disappearance, transient failures visible only in docker events, Gunicorn timeout, kill, exit, boot and PID replacement, database, Redis and proxy failure signatures, readiness failure, ten missing-evidence cases, sanitization and the CLI exit codes 0/1/3 |
| Timing stability | Earlier, one intermittent failure was traced to a test-schedule error: 12 overload ticks over 2.75 s can split 6/6 across a 2 s window, exactly at quota. Fixed with 16 ticks; worst-case alignment was checked exhaustively. Then 24 of 25 loop runs of the timing tests passed. The one failure ran 578 s during a Windows Modern Standby (10:41:57–10:49:14): the 20 s drain bound expired, and the test correctly reported 160 pending observations |
| ruff check and format | Clean |
| Launcher | Parses with 0 errors; 7 invalid combinations refused. `Start-Process` passes `{{json .}}` to `docker events` as one argument |
| Synthetic infrastructure evidence (PowerShell 5.1 BOM files) | Healthy window exit 0; injected OOM event exit 1; secrets absent from the sanitized logs, which do not trip the packager's refusal pattern |

## 2026-12-20 harness validation (no stack started)

| Check | Source | Result |
| --- | --- | --- |
| `tests/test_perf01_harness.py` | `3fcfd4b` | 16 passed (9.4 s): schedule, backward-compatible CLI, phase windows and workload arithmetic, reconciliation, retry accounting, receipt mismatch, criteria, simulated quota or overload with retries, response lost after commit, `backlog_limit` abort, replay, wrong-token refusal, sampler phase summaries |
| ruff check and format | `3fcfd4b` | Clean (backend and changed scripts) |
| PowerShell parse and parameter validation | `3fcfd4b` | 0 parse errors; 7 invalid combinations refused before any start |
| Linux helpers (`preflight.sh`, `watchdog.sh`, `collect-evidence.sh`, `pull-locked-images.sh`) | transfer package | `bash -n`; watchdog fail-closed, healthy and breach paths; evidence secret refusal and packaging |

None of this is runtime qualification. The live sampler, Linux paths, Stage D
profile and recovery catalog comparison have not executed.

## 2026-12-17 qualification (current source)

Run under a 3 GiB host-memory watchdog; Docker VM page cache dropped every
10 s. Evidence under `Desktop/ums/qualification-evidence/`.

| Stage | Source | Result |
| --- | --- | --- |
| `qualify_recovery.ps1` | `cd845e6` | **Passed**, 164.5 s. 121 tables identical by count and digest after PITR and logical restore; 22/22 classes; 168 post-target rows excluded; PITR RTO 14.31 s; logical 7.76 s; artifacts 5/5 |
| `qualify_production.ps1 -MultiController -BenchmarkDevices 50 -Admission` | `cd845e6` + `ecb5ee8` | **Passed** (attempt 3), 692 s, 7/7 scenarios. Attempt 1 failed: probe queued behind held requests with 2 threads. Attempt 2: holds inside the API container exhausted memory and the run was killed. Both fixed in `ecb5ee8` |
| `qualify_production.ps1 -RollbackImage common-ums:release-d34f240` | `ecb5ee8` | **Passed**, 405 s; rollback image `sha256:423aba92…` |
| Browser Track E (`test_track_e_browser.py`) | `7ae8d02`, frontend `cffe9af` | **Passed**, 2604 s: 6/6 `@live`, replay, revocation, 1/1 `@withdrawn` |
| Frontend lint, `tsc`, vitest | `cffe9af` | Passed; 106/106 unit tests |
| ruff check and format (backend, changed scripts) | `7ae8d02` | Passed |
| PERF-01 | — | Not run. Preflights: 4.71 GiB, then 5.98 GiB free, against 7–8 GiB needed |
| 50-device harness smoke (`-MultiController -BenchmarkDevices 50 -BenchmarkSweeps 3`) | `892bba3` + launcher changes later committed as `204e663` | Stopped by the launcher's 3 GiB guard before load; teardown 0. Exercised the Windows branch of the new memory guard only |
| Recovery rerun (catalog comparison) | `204e663` | Not run: free memory fell to 4.69 GiB, against about 5.3 GiB needed |

The `-Stage postgres` regression of record stays `473ade0` (240 passed,
88%). Application code is unchanged since then.

## 2026-12-14 qualification (current source)

| Stage | Source | Result |
| --- | --- | --- |
| `-Stage postgres` | `473ade0` | 240 passed, 5 skipped, 2 deselected, 88% statement coverage, 353 s |
| `-Stage bms-timescale` | `473ade0` | 1 passed |
| `-Stage timescale` | `473ade0` | 2 passed, 245 deselected |
| Track E four-application (`test_track_e_integration.py`) | `473ade0`, vendor `55283ef`, collector `214f699` | 1 passed, 48 s |
| Cross-process protocols (`test_track_e_protocols.py`) | `a77a55a`, collector `9fda14d` | 1 passed, 180 s |
| Collector suite | `9fda14d` | 61 tests OK (Docker broker tests included) |
| Vendor unit tests | `55283ef` | 32 OK on PostgreSQL (1 skipped); 32 OK in memory (4 skipped) |
| Main browser suite | frontend `4f39f92` | 36 passed, 24 skipped (documented desktop-only skips) |
| Vendor console browser | `4169aff`/`55283ef` | 15 passed |
| `qualify_distributed.ps1` | `5767cee` | **Passed**: 21 phases uninterrupted, teardown 0, minimum free 4.01 GiB; evidence under `Desktop/ums/qualification-evidence/2026-12-14-distributed-5767cee` |
| `qualify_production.ps1 -RollbackImage common-ums:release-d34f240` | `7aea653` | **Passed** in 307 s: schema gates, TLS, non-root Gunicorn, workers, Beat, private reports volume, backup, restart, rollback to `d34f240` and back |
| `qualify_distributed.ps1` (earlier attempt) | `a77a55a` | Incomplete. Ten phases passed (verify, seed, registration, observability_baseline, alerts, observability_degraded, revoke_analyst_source, report_revocation_check, restore_analyst_source, maintenance), then host memory pressure stopped the run. Not acceptance |

2026-12-17: `qualify_recovery.ps1` at `8c6a14b` did not complete. Free
memory fell from 4.65 to 2.45 GiB during the runner's dependency install. The
watchdog stopped the project's containers, and the script exited 137 and tore
down its project. This produces no recovery evidence. The browser Track E
harness (`7d63ad5`, `8b7ce50`) is statically validated only.

Heavyweight stages ran sequentially under a host watchdog with a 3 GiB
floor. Production deployment, PERF-01 over HTTPS, recovery and browser-level
Track E have not run at this source.

## Latest owner-qualified run

The prior 64-test run failed at teardown when a BACnet foreign key referred to
a table outside Django's flush set. BACnet classes now load from
apps.devices.models at startup. The migration test asserts both BACnet tables
are in Django's introspected flush set after migration restoration.

The owner reran the isolated PostgreSQL/TimescaleDB suite against the healthy
loopback qualification service. All **73 tests and three subtests passed in
61.28 seconds**, including 20 PostgreSQL cases. Combined statement coverage
was **74%** (3,653 measured, 936 missed). The run reported no test, teardown,
or targeted warning failures with warning-as-error flags.

The next owner run qualified edge.0001 and the two candidate router cases.
The warning-as-error run passed **75 tests, including 22 PostgreSQL cases,
and three subtests in 70.93 seconds**. Combined statement coverage was
**77%** (4,053 statements, 916 missed). There were no reported test, teardown,
or targeted warning failures. This result covers the candidate URLconf used
by the two router cases, not deployment on the application's primary router.

The subsequent owner run exercised workspace.0001, telemetry.0002 and the
primary capability endpoint. It reported **78 passed, one failed, and three
subtests passed in 81.46 seconds**, with **78%** combined coverage (4,379
statements, 985 missed). No migration teardown or targeted warning failures
were reported. The failing BMS case completed its authorized streaming
download. Its next request raised psycopg's closed-connection error.

Django's test client closes the exhausted streaming response while
request-finished database cleanup is disconnected. The test called
`response.close()` a second time after Django reconnected cleanup. This closed
the live PostgreSQL session inside pytest's rollback transaction. The test now
asserts that consuming the stream closed the response and retains the following
403 check. A clean PostgreSQL rerun is required.

The owner then passed **83 tests and three subtests in 87.24 seconds**, including
24 PostgreSQL cases. Combined statement coverage was **77%** (4,598 statements,
1,070 missed). There were no reported teardown errors or targeted warnings.
This run verified streaming response cleanup, the subsequent 403, tenant
provenance migration telemetry.0003, and concurrent collector capacity. The
expanded BMS scenario still ran against the previous qualification URLconf.

The owner then ran the primary-router suite and passed **85 tests and three
subtests in 90.54 seconds**, with **78% combined statement coverage**
(4,742 measured, 1,059 missed). No teardown failures or targeted warnings
were reported. The passing cases covered the mounted BMS and report workflows,
default-off switches, request limits, OpenAPI, credential rotation and
revocation, buffered replay and mocked vendor transport. This run used
ordinary history tables and did not qualify actual hypertables.

## Owner qualification at `57803cf`

The owner ran `bash scripts/qualify_common_ums.sh` against the isolated
loopback target. The preflight identified PostgreSQL 17.12 at
`127.0.0.1:55432` and available TimescaleDB 2.32.1. The script exited 0,
with no reported test, teardown, or targeted warning failures.

| Phase | Passed | Deselected | Subtests | Wall time | Statement coverage |
| --- | ---: | ---: | ---: | ---: | --- |
| Ordinary PostgreSQL | 92 | 2 | 3 | 93.66s | 79% (5,182 measured, 1,112 missed) |
| Actual hypertables | 2 | 92 | 0 reported | 46.23s | 69% (5,182 measured, 1,607 missed) |

The coverage data has not been combined. The ordinary pass included
`metrics.0002`, utility APIs, and the platform license status route.
`test_upgrade_and_ingest_on_real_hypertables` checked the installed extension
version and the exact numeric/state registration set. It upgraded populated
history to `telemetry.0004`, verified ordered composite primary keys and
the event unique indexes, compared all synthetic history fields including original
IDs and ownership, and checked sequence continuity after new inserts. It
rejected incompatible unique indexes and ordinary reversal after conversion,
checked that the applied migration record remained, and verified time-bucket
aggregation, configured policies and an index-backed history query.
The two-worker test checked event deduplication, numeric/state ingestion, and
latest-value preservation for delayed data. The mounted BMS variant checked
collector revisions, batch receipts, workspace, widgets and private reports
against the converted database. Operational application requires separate
approval.

## Owner onboarding and equipment qualification

From base `57803cf` with the commissioning changes uncommitted, the owner ran
`postgres` and `bms-timescale` against the verified isolated PostgreSQL 17.12
and TimescaleDB 2.32.1 environment.

| Phase | Passed | Deselected | Subtests | Wall time | Statement coverage |
| --- | ---: | ---: | ---: | ---: | --- |
| Ordinary PostgreSQL | 94 | 2 | 3 | 68.97s | 80% (5,570 measured, 1,135 missed) |
| BMS on actual hypertables | 1 | Not reported | None reported | 21.42s | 71% (5,188 measured, 1,504 missed) |

The focused run reported `CoverageWarning: Module collectors was never
imported`. Neither phase reported a test failure, teardown failure or
targeted warning failure. Coverage was measured separately. These runs
qualify `configuration.0003`, the equipment preview/apply and scoped detail
flows, offline BACnet setup, and onboarding with owner-only credential
files. The BMS case passed on actual hypertables and covered the mounted
ingestion, workspace and private reporting paths. The migration conversion
case remains qualified by the prior run.

## Owner measurement-role and trends qualification

The owner ran `bash scripts/qualify_common_ums.sh postgres` on the
`57803cf` worktree containing `configuration.0004` and the trend APIs.
The tool verified PostgreSQL 17.12, available TimescaleDB 2.32.1, and the
isolated loopback qualification connection at `127.0.0.1:55432`.

| Passed | Deselected | Subtests | Wall time | Statement coverage | Exit |
| ---: | ---: | ---: | ---: | --- | ---: |
| 96 | 2 | 3 | 50.95s | 80% (5,735 measured, 1,155 missed) | 0 |

The run reported no failures, teardown errors, or targeted warning failures.
It covers migration `configuration.0004`, required and optional equipment
roles across multiple devices, unit and measurement validation, independent
resource authorization, and bounded consumption and production trends.
The earlier successful actual TimescaleDB results remain separate.

## Local database-independent checks

The pre-commissioning database-independent run passed 69 tests and three subtests in
3.44 seconds, with 29 PostgreSQL cases deselected. Statement coverage was
54% (5,694 measured, 2,598 missed). The two targeted SQLite smoke tests also
passed, including equipment role scope and required-binding validation.
The smoke harness did not apply telemetry.0004.
Generate and validate the primary OpenAPI schema with
`uv run --locked python backend/manage.py spectacular --settings=config.settings.test --file /tmp/common-ums-openapi.yaml --validate --fail-on-warn`.

```bash
DATABASE_URL=postgresql://unused:unused@127.0.0.1:1/unused \
REDIS_CACHE_URL=redis://127.0.0.1:1/0 \
REDIS_BROKER_URL=redis://127.0.0.1:1/1 \
CELERY_RESULT_BACKEND=redis://127.0.0.1:1/2 \
uv run --locked --extra dev pytest -m 'not postgres'
```

## Owner qualification of checkpoint 4642582

The owner committed `4642582` on `feature/refactoring` and ran
`bash scripts/qualify_common_ums.sh postgres` against isolated PostgreSQL
17.12 with TimescaleDB 2.32.1 available.

| Passed | Deselected | Subtests | Wall time | Statement coverage | Exit |
| ---: | ---: | ---: | ---: | --- | ---: |
| 104 | 2 | 3 | 57.47s | 81% (6,269 measured, 1,175 missed) | 0 |

The run reported no test failures, teardown errors, or targeted warning
failures. It covers equipment catalogs, inactive commissioning and
checksummed publication, equipment analytics and independent device scope,
and role-bound dashboard publication and authorized data. The earlier
actual hypertable results remain separate.

## Owner qualification of the protocol and rollup working tree

The owner ran `bash scripts/qualify_common_ums.sh postgres` on the
`feature/refactoring` working tree based on `4642582`. The script verified
PostgreSQL 17.12 and TimescaleDB 2.32.1 availability on the isolated target.

| Passed | Deselected | Subtests | Wall time | Statement coverage |
| ---: | ---: | ---: | ---: | --- |
| 112 | 2 | 3 | 88.33s | 82% (6,879 measured, 1,229 missed) |

The supplied transcript reports no failures, teardown errors or targeted
warning failures. The saved coverage data reproduces the statement counts.
The transcript does not include a separate process-exit-code check.
This qualifies the RTU commissioning, authenticated trap and MQTT
processing, and metering-plan rollup changes on ordinary PostgreSQL,
including `alerts.0003`, `business.0004`, `devices.0004–0006`, and
`protocols.0003–0004`. The previously qualified actual TimescaleDB runs
and the focused collectors coverage warning remain recorded separately.

Before the owner run, 76 database-independent tests and three subtests
passed in 4.71 seconds with 38 deselected and 52% statement coverage.
The SQLite smoke harness passed 16 focused cases in 16.23 seconds with
telemetry.0004 excluded.

The tested changes were committed in `05f9e55`, alongside the separate
indicators and operations scope. The 37 protocol paths and 30 indicator
paths match the combined commit's changed files.

## Owner qualification of checkpoint 05f9e55

| Stage | Passed | Subtests | Deselected | Wall time | Coverage |
| --- | ---: | ---: | ---: | ---: | --- |
| PostgreSQL 17.12 | 118 | 3 | 2 | 69.30s | 83% (7,774 measured, 1,320 missed) |
| Mounted BMS on TimescaleDB 2.32.1 | 1 | — | — | 21.61s | 60% (7,225 measured, 2,914 missed) |

The focused stage reported the existing collectors module coverage warning.
Neither stage reported test or teardown failures. The focused test covers
the mounted BMS workflow and shared workspace/report paths. The earlier
dedicated hypertable qualification remains recorded separately.

## ESG and operations candidate

Local checks exercised factor validity and immutable factor snapshots,
source ownership, dashboard and report authorization, measurement
evaluation and recovery, recipient revocation, delayed escalation,
provider retries and abandoned claims, and the work-order lifecycle.
The maintenance test exercises two concurrent database sessions on
PostgreSQL. Its local SQLite run covers serial idempotency. The SQLite
harness omits telemetry.0004 and supplies smoke evidence only.

The ordinary selection collects 123 cases. The original Ubuntu candidate
workspace lacked permission to the Docker socket. The Windows checkpoint
below records subsequent execution against the reviewed isolated database.
Published historical hypertable migration evidence remains unchanged.
The 85% target still applies to the ordinary PostgreSQL regression.

| Local verification | Result |
| --- | --- |
| Database-independent suite | 81 passed, three subtests, 44 deselected in 8.45 seconds; 50% (9,078 statements, 4,577 missed) |
| Focused SQLite smoke | 18 passed in 37.03 seconds |
| Ruff, formatting, offline lock, Django checks and Git whitespace | Passed |
| Django migration autodetection | No changes detected. The database-history probe warned that the local PostgreSQL test endpoint was unreachable |
| Strict OpenAPI and frozen contract comparison | Passed. Six earlier schemas preserve all operations and components |

There are no candidate performance, recovery or real worker measurements.

## Native Windows qualification

Use PowerShell and Docker Desktop in Linux container mode. Run from the
repository root. The PowerShell launcher verifies the disposable Compose
database and its loopback publication. Tests then run in a digest-pinned
Python 3.13 Linux container that shares the database container's network
namespace. A loopback relay maps port 55432 to PostgreSQL's port 5432 inside
that namespace and preserves the test suite's expected database address.
The test container mounts source read-only and copies the backend source
and lockfile into a Linux-native temporary filesystem. It syncs from
`uv.lock` and tests BMS credential-file permissions on that filesystem.
The Bash runner remains the Linux host workflow.

```powershell
.\scripts\qualify_common_ums.ps1 -Stage postgres
.\scripts\qualify_common_ums.ps1 -Stage bms-timescale
```

`-Stage timescale` selects the complete TimescaleDB subset.
`-Stage all` runs the ordinary and complete TimescaleDB selections in order.
Keep runs against this Compose project sequential. The runner prints the
temporary coverage directory and uses a separate file for each stage. It
leaves the isolated container available for reuse.

For native Windows development, set
`$env:UV_PROJECT_ENVIRONMENT = '.venv-windows'` before
`uv sync --locked --extra dev`. The Docker runner creates its own temporary
Linux environment.

### Windows candidate checkpoint

The application source and tests match
`1f25cf860b8ef68e384543cfb412daae4366dff0` on `feature/refactoring`.
Docker Desktop ran the tests on CPython 3.13.11 against PostgreSQL 17.12
with TimescaleDB 2.32.1 available. The separate native Windows environment
used CPython 3.13.17. Its first regression attempt reported 110 passed,
13 pytest temporary-directory permission errors, two deselections, and
three passing subtests. The Linux runner retained the existing test
assertions and used its own temporary filesystem.

| Stage | Passed | Subtests | Deselected | Wall time | Statement coverage | Exit |
| --- | ---: | ---: | ---: | ---: | --- | ---: |
| Ordinary PostgreSQL | 123 | 3 | 2 | 309.86s | 84% (9,323 measured, 1,502 missed) | 0 |
| Focused mounted BMS on TimescaleDB | 1 | 0 | 0 | 80.02s | 54% (9,263 measured, 4,266 missed) | 0 |

The ordinary run applied the candidate migrations in the test database.
The focused run exercised the mounted BMS flow, actual telemetry hypertables,
and existing TimescaleDB policies. An initial run failed the test's loopback
port assertion. The verified relay corrected the runner configuration while
preserving the test. Neither passing stage reported a targeted warning or
teardown failure. The locked dependency sync, Ruff checks, Django system
check, and migration autodetection passed.
Strict schema generation with the release's `VERSION=1.3.0-rc.1` and
`SCHEMA_PATH_PREFIX=^/api(?=/)` reproduced the frozen OpenAPI artifact.
The development Compose migration gate rejected an unmigrated isolated
database and accepted the running development database with migrations applied.
A simulated nonloopback publication was rejected and the launcher restored
the inherited process environment and working directory.
The corrected launcher repeated the 123-case candidate regression in
258.08 seconds with the same coverage, subtests, and deselections.

## Alert lifecycle and scheduler follow-up

The follow-up adds the `alerts.0005_trap_clear_oid` migration and synthetic
tests for SNMPv3 recovery, replay, entitlement revocation, and maintenance
suppression. The notification tests cover cooldown eligibility and the
concurrent-trigger case verifies one incident with two occurrences.

The scheduler tests use fake SNMP and Modbus dispatch and a fake collector
adapter. They exercise tenant scoping, measurement selection, retries,
partial results, and expiry of a poll attempt while the adapter is running.
The watchdog marks both records failed and the late result cannot replace
the latest measurement. Distributed worker and broker acceptance remain open.

The focused mounted BMS stage passed one case on actual TimescaleDB 2.32.1
in 88.12 seconds at 54% statement coverage (9,320 measured, 4,313 missed).
The qualification test database was removed. Strict OpenAPI validation
reproduced the frozen artifact and migration autodetection found no drift.

The final ordinary regression on PostgreSQL 17.12 passed 128 cases and
three subtests with two TimescaleDB cases deselected in 252.28 seconds.
It covered 8,050 of 9,380 statements, or 85.82%. Both stages exited zero
and reported no targeted warning or teardown failures. The ordinary and
focused coverage data were recorded separately.

## Derived-indicator alert qualification

The focused PowerShell stage `indicator-alert` runs the PostgreSQL integration
case for audited alert-rule preview/publication, due-rule claim and enqueue,
derived-result evaluation, duplicate suppression, and immediate denial after
an underlying telemetry grant is revoked. The standard `postgres` stage
remains the release regression and does not change meaning.

On the current derived-alert worktree, PostgreSQL 17.12 passed 129 tests and
three subtests; two TimescaleDB cases were deselected. Ordinary statement
coverage was 85.77% (9,593 statements, 1,365 missed), runtime 319.25 seconds,
exit 0. No targeted warning or test-database teardown failures were reported.
The focused `indicator-alert` stage passed one test in 118.38 seconds. Its
51% focused coverage is diagnostic and separate from the ordinary result.
The additive schema changes are `alerts.0006` and `alerts.0007`. No public API
contract changed. Actual Celery worker/Redis execution remains unqualified.

## Equipment analytics dashboard qualification

The focused PowerShell stage `equipment-analytics` runs the mounted equipment
intensity and published-widget case. The ordinary PostgreSQL 17.12 regression
of the working tree that adds equipment analytics widgets passed 133 tests and
three subtests, with two TimescaleDB cases deselected, in 311.71 seconds
(launcher 354.47 seconds), exit 0. Statement coverage was 86.05% (10,804
statements, 1,507 missed). No targeted warning or teardown failure was
reported. The focused BMS TimescaleDB stage was not rerun because no
storage, ingestion or BMS read path changed. Lock, Ruff lint and format,
Django system check and migration autodetection passed. Strict OpenAPI
`1.9.0-rc.1` generation passed and preserved every 1.8.0-rc.1 path,
operation and component.

## Dashboard template catalog qualification

Ordinary PostgreSQL 17.12 regression of the template catalog working tree:
137 passed, three subtests passed, two TimescaleDB cases deselected, in
353.84 seconds (launcher 398.97 seconds), exit 0. Statement coverage was
86.33% (11,343 statements, 1,551 missed). The focused mounted BMS stage
passed one case on TimescaleDB 2.32.1 in 86.72 seconds (launcher 130.61
seconds), exit 0. It was rerun because shared workspace validation and
navigation changed; focused coverage was 49.92% and is diagnostic only.
Neither stage reported targeted warning or teardown failures. Lock, Ruff
lint and format, Django system check, migration autodetection and
`git diff --check` passed. Strict OpenAPI `1.10.0-rc.1` generation passed.
Compared with 1.9.0-rc.1, every path and operation is unchanged. The only
component changes are a new optional `display` property on the five widget
definition schemas.

## Trend and recent-event widget qualification

Ordinary PostgreSQL 17.12: 138 passed, three subtests passed, two
TimescaleDB cases deselected, 349.83 seconds (launcher 398.02 seconds),
exit 0. Coverage was 86.45% (11,455 statements, 1,552 missed). The focused
mounted BMS stage on TimescaleDB 2.32.1 passed one case in 72.36 seconds
(launcher 112.16 seconds), exit 0, with 49.74% focused coverage. No targeted
warning or teardown failures were reported. Lock, Ruff, Django check,
migration autodetection and diff checks passed. OpenAPI `1.11.0-rc.1` passed
strict generation. Against 1.10.0-rc.1, it adds an optional `bucket_hours`
query parameter, optional response fields and four equipment widget-kind
enum values. No existing path, parameter or property was removed or changed.

## Equipment, delivery and maintenance report qualification

Focused stage `dashboards-reports` (pinned Linux runner, PostgreSQL 17.12):
four passed in 84.76 seconds. An earlier attempt stalled for about 20 minutes
while the host was under memory pressure. The rerun, with
`faulthandler_timeout=240`, did not stall. It exposed one brittle string
assertion on float-derived quantities, which was corrected.

Ordinary PostgreSQL 17.12 regression: 139 passed, three subtests passed, two
TimescaleDB cases deselected, 370.41 seconds (launcher 416.36 seconds),
exit 0. Coverage was 86.50% (11,590 statements, 1,565 missed). The focused
mounted BMS stage on TimescaleDB 2.32.1 passed one case in 53.62 seconds,
exit 0, with 49.51% focused coverage. No targeted warning or teardown
failures were reported. Lock, Ruff, Django check, migration autodetection
and diff checks passed. No API paths changed; the new sources use the
existing report routes.

## Unified onboarding (configure phase) qualification

Ordinary PostgreSQL 17.12: 140 passed, three subtests passed, two
TimescaleDB cases deselected, 231.90 seconds (launcher 268.23 seconds),
exit 0. Coverage was 86.78% (12,018 statements, 1,589 missed). The focused
mounted BMS stage on TimescaleDB 2.32.1 passed one case in 73.95 seconds,
exit 0, with 49.05% focused coverage. It applied the additive
`configuration.0005_onboarding_revision` migration on TimescaleDB. No
targeted warning or teardown failures were reported. Lock, Ruff, Django
check, migration autodetection (against the disposable database) and diff
checks passed. Strict OpenAPI `1.12.0-rc.1` adds four platform-admin paths
and no other changes. `test_onboarding.py` builds a utility customer from an
empty database through one manifest and covers:

- preview rollback and atomic conflict rollback
- idempotent reapplication and explicit workspace publication
- rejection of secret-like keys, unknown references and unknown users
- export, history, and superuser-only access
- reads by a floor-scoped user through the primary router
- access from another tenant

## Onboarding activation and synthetic customer acceptance

`tests/test_customer_scenarios.py` declares two customers only through
onboarding and activation manifests. Each uses a synthetic Ed25519-signed
license imported through the manifest.

Scenario A (BMS), exercised through the primary router:
- BACnet controller commissioning and edge collector activation.
- The collector heartbeat, configuration pull, acknowledgment and batch
  ingestion.
- A KPI dashboard read.
- A numeric alert that routes a WEB notification to the recipient group's
  inbox.
- A scheduled report owned by the declared engineer, generated and downloaded
  privately with the ingested value.
- A floor-scoped user denied the other floor's equipment.

Scenario B (utility):
- Two concerns and two sites, staged Modbus TCP commissioning, and electricity
  and steam utility systems.
- Multi-device roles, a derived indicator, organization rollups and a Scope 2
  inventory.
- Executive, electricity, steam and maintenance templates.
- Alert routing with a delayed escalation tier that is suppressed on
  acknowledgment.
- Runtime maintenance producing exactly one work order.
- A scheduled rollup report owned by the analyst and kept private.
- Site-scoped operator isolation.
- Revocation of one source grant hiding only the emissions widget.

Across both customers, no user reaches the other tenant, its dashboards or
its artifacts. Preview of configuration and activation leaves no collectors,
rules or revisions. Collector credentials never appear in revision evidence.

Focused `dashboards-reports` stage in the pinned Linux runner: six passed in
137.75 seconds. Iterations before that exposed and fixed:
- three fixture errors (event-key collisions and length, report slot timing);
- three wrong test expectations: the readiness state, the work-order query
  parameter and a related name;
- one real onboarding gap: notification preferences could not be declared.

Ordinary PostgreSQL 17.12: 141 passed, three subtests passed, two TimescaleDB
cases deselected, 291.14 seconds (launcher 327.11 seconds), exit 0. Coverage
was 86.59% (12,398 statements, 1,662 missed). The focused mounted BMS stage on
TimescaleDB 2.32.1 passed one case in 56.23 seconds, exit 0, with 48.90%
focused coverage. No targeted warning or teardown failures were reported.
Lock, Ruff, Django check, migration autodetection and diff checks passed.
Strict OpenAPI `1.13.0-rc.1` adds two activation paths and no other changes.
These tests call worker task bodies (`evaluate_numeric_alert`,
`route_recent_occurrences`, `dispatch_pending`, `dispatch_due_reports`,
`generate_report` and `schedule_due_plan`) in-process. They do not establish
distributed Celery and Redis acceptance (Gate 3).

## Comparison widgets and Gate 2 evidence

Ordinary PostgreSQL 17.12: 142 passed, three subtests passed, two TimescaleDB
cases deselected, 295.31 seconds (launcher 327.68 seconds), exit 0. Coverage
was 86.65% (12,449 statements, 1,662 missed). The focused mounted BMS stage
on TimescaleDB 2.32.1 passed one case in 66.71 seconds, exit 0, with 48.81%
focused coverage. No targeted warning or teardown failures were reported.
Lock, Ruff, Django check, migration autodetection (disposable database) and
diff checks passed.

`test_equipment_comparisons_site_comparison_and_distribution` covers:
- intensity comparison with per-asset completeness, where an asset without
  data stays null rather than zero;
- publication rejection of incompatible roles, too few assets and duplicates;
- site comparison and distribution reads;
- all-or-nothing visibility when one compared asset becomes unreadable.

OpenAPI `1.14.0-rc.1` was generated strictly. Compared with 1.13.0-rc.1, the
only changes are the documented comparison additions: the widget-kind enum
values, the `assets` and `comparison` properties, and `asset` becoming
optional on the equipment widget definition.

## Gate 3 distributed Celery/Redis qualification (in progress)

`.\scripts\qualify_distributed.ps1` builds the disposable Compose project
`common-ums-distributed` from `infrastructure/docker/compose.distributed.yml`.

**Infrastructure:**
- TimescaleDB 2.32.1 on tmpfs and Redis 7 with no persistence.
- Two real Celery workers on queues `scheduler`, `operations`,
  `notifications`, `business`, `reports` and `telemetry`, plus Celery Beat.
- A driver using the locked environment (`uv sync --locked`) in the pinned
  runner image.
- Runtime services share an `internal: true` network: no host ports and no
  egress, so no operational database, queue, device or provider is reachable.
- The driver refuses to run unless it sees database `common_ums_distributed`
  on host `postgres` and broker host `redis`.
- Production Celery semantics are kept: late acknowledgment, reject on worker
  loss, prefetch 1 and the kombu default visibility timeout of 3600 s.
- Faults are deterministic. The driver holds the report-run row lock, so a
  real worker blocks inside `generate_report`; the orchestrator then
  SIGKILLs that worker container. Teardown removes only the project's
  containers, networks and volumes.

**Two complete runs (worker concurrency 2) recorded identical outcomes:**

| Phase | Result |
| --- | --- |
| Identity | `common_ums_distributed` on `postgres`, Redis 7.4.12, eager false, late acknowledgment and reject-on-lost true, prefetch 1 |
| Registration | Two workers consuming all six queues, with the alert, routing, dispatch, report and maintenance tasks registered |
| Alerts | Ten concurrent `evaluate_numeric_rule` messages produced one incident and one TRIGGERED occurrence. Beat-driven routing and dispatch delivered the web notification in 9.04 s; the delayed escalation tier stayed PENDING until its scheduled time |
| Worker crash | Worker SIGKILLed while blocked inside `generate_report`. The killed transaction rolled back, the run stayed QUEUED, and `dispatch_due_reports` re-offered it; it succeeded 48.18 s after the lock was released, with one run for the slot and one stored artifact |
| Background authorization | The execution user's source grant was revoked by a separate process after the run was queued and claimed. The worker failed it with `REPORT_SCOPE_OR_PARAMETERS` and no artifact |
| Maintenance | Six concurrent `dispatch_due_maintenance` messages produced one work order |
| Scheduler restart | Two Beat restarts around a due slot left one run for the slot, which succeeded |
| Broker outage | With Redis stopped, publication failed after 20.2 s (`RuntimeError` after bounded retries). The durable report run committed to PostgreSQL during the outage |

**Broker recovery.** Worker and Beat logs show both workers reconnecting and
processing `dispatch_due_reports` and `generate_report` after Redis
restarted. The driver's recovery assertion still failed in both runs. It
called the broker inside its polling predicate, which raised during
reconnection. The driver now treats transient errors as "not yet", reports
the last error on timeout, and prints tracebacks to stdout. The third run,
with worker concurrency 1 to reduce memory, was stopped by host memory
pressure (0.5 to 1.3 GB free while another Docker stack ran) before
reaching this phase.

Broker-recovery evidence, the observability snapshot and complete stage
acceptance are therefore still outstanding. Gate 3 is not accepted.

**Third run** (worker concurrency 1, run under host memory load). Every phase
through the broker outage passed again:
- Ten concurrent evaluations produced one incident and one trigger;
  evaluation took 3.06 s and web delivery 7.21 s.
- worker-b, the other worker this time, was SIGKILLed during report
  generation; the run recovered 36.13 s after release, with one run and one
  artifact.
- Revocation failed the held run with no artifact.
- Six concurrent maintenance dispatches produced one work order.
- Two Beat restarts left one run for the slot, which succeeded.
- Publication failed after 19.5 s while the broker was stopped.

In `broker_recovery`, both waits completed for the first time:
- both workers answered `ping` after Redis restarted;
- the run committed during the outage reached SUCCEEDED.

The phase then failed while writing its evidence (a boolean predicate result
used as the worker list), so the reconnection and recovery durations were not
recorded and `observability` did not run. The driver is fixed. A final
complete run is still required for timed broker-recovery evidence and the
observability snapshot.

### Security audit notes (read-only review)

- **Defaults.** JWT authentication and `IsAuthenticated` are the defaults.
  The only unauthenticated views are:
  - login and refresh;
  - the edge collector API, which uses its own `Edge` token, compares a
    SHA-256 digest in constant time and requires HTTPS;
  - the provider receipt callback, which uses HMAC-SHA256 over the timestamp
    and exact body with constant-time comparison and a five-minute window.
- **Raw SQL** appears only in `configure_timescale` and health and dependency
  checks, with constant table names, `quote_name` and bound parameters.
- **Unsafe constructs.** No `mark_safe`, `eval`, `pickle`, unsafe YAML
  loading or logging of tokens and passwords.
- **Preview isolation.** Onboarding and activation preview call only
  configuration services. Direct broker publication (`.delay`) appears only
  inside scheduled tasks, such as indicator, ESG and poll dispatch. Report
  and derived-alert enqueueing use `on_commit`. Preview rollback therefore
  has no broker or external side effects.

**Fourth run** (3.8 GB free at start, worker concurrency 1). Passed phases:

| Phase | Result |
| --- | --- |
| Identity, registration | Passed |
| `observability_baseline` | Both workers responding, all six queue depths 0 |
| Alerts | Ten concurrent evaluations produced one incident and one trigger in 2.01 s; web delivery 6.02 s; escalation pending |
| Worker crash | worker-a SIGKILLed |
| `observability_degraded` | Only worker-b responding while worker-a was down; queues 0 |
| Crash recovery | Recovered 8.03 s after release; one run, one artifact |
| Revocation after queueing | FAILED run, no artifact |
| Maintenance, now split | (1) normal Beat re-evaluation created the work order 62.09 s after the threshold-crossing reading, with no forced due date. (2) The plan was then forced due and six concurrent `dispatch_due_maintenance` messages all returned 0, leaving one work order. The earlier 90 s failure was a test race against the scheduler's 60 s due deferral, not a defect |

**Monitors phase failed.** The `MISSING` condition applies a grace period
of `max_age_seconds` measured from monitor creation; a monitor that has
never had a reading triggers only after that period. The test configured
600 s and evaluated about eight minutes after seeding, so this is correct
behavior and a test configuration error. Both monitors now use 60 s. The
remaining phases did not run. A further full run is required. Teardown
exit code was 0.

## Final Gate 3 and Gate 4 qualification (2026-12-01)

Environment:
- Windows 11 host with 15.4 GB RAM.
- Docker Desktop WSL 2 VM with 8 CPUs and 7.45 GiB.
- The owner's `debonair-utility-management-system` development stack was
  suspended with approval for the duration (see HANDOFF).
- Host free memory stayed between 1.0 and 3.5 GB. Heavyweight stages ran
  sequentially.

### Distributed runs 5–8

Runs 5–7 failed and found two harness defects and one product defect:

| Run | Failure | Root cause | Correction |
| --- | --- | --- | --- |
| 5 | Seed: `'modbus-sim' does not appear to be an IPv4 or IPv6 address` | Protocol setup correctly rejects a single-label name. It accepts IPs or qualified domain names | The simulator is reached through the internal alias `modbus-sim.qualification.test` |
| 6 | Calculations: 8 × `PermissionDenied` | Calculation services authorize writes (`business.add_derivedmetricvalue`, `business.add_emissioninventoryresult`). The seeded analyst role had view permissions only. Authorization was correct | The distributed seed grants the analyst those two permissions. The scenario manifest is unchanged |
| 7 | `collection_late`: no collector entered a Modbus read | **Product defect:** collector packages are not Django apps, so `autodiscover_tasks()` never imported `collectors.*.tasks`. A dedicated `-Q collector.modbus` worker logged `Received unregistered task of type 'collectors.modbus.execute_poll_run'` and discarded every poll. The production `collector-worker` uses the same command | `CELERY_IMPORTS` loads both collector task modules. `test_celery_registration.py` starts a fresh process like a worker and requires both poll tasks; with an empty `CELERY_IMPORTS` the task is absent |

In a focused debug run after the fix, the late-result check counted rows
from the next scheduled poll, which ends within the same window. Expired
run 4 had 0 rows; run 5 had one batch of 2 received and 2 inserted. The
harness now attributes rows by the run's ingestion batch.

**Run 8 passed every phase in one uninterrupted run** of 909.5 s, with
teardown exit 0:
- Code under test: the source committed as `c3c172c`. Run 8 ran against the
  uncommitted working tree, and only the evidence files were added afterwards.
- Evidence: `docs/common-ums/evidence/distributed-run-8/`.

| Phase | Measured result |
| --- | --- |
| Registration | worker-a and worker-b consume six queues; `modbus@` consumes only `collector.modbus`; 17 registered tasks per worker |
| Alerts | Ten concurrent evaluations, 1 incident, 1 trigger, 1.01 s; web delivery 7.02 s; escalation pending |
| Worker crash | worker-a SIGKILLed inside `generate_report`; recovered 2.0 s after the lock release; 1 run for the slot, 1 artifact |
| Revocation after queueing | Run FAILED `REPORT_SCOPE_OR_PARAMETERS`, 0 artifacts |
| Maintenance | Beat created the order 56.04 s after the threshold reading; six forced concurrent dispatches all returned 0; 1 work order |
| Stale and missing monitors | 2 incidents, 2 triggers, no duplicates over later Beat cycles |
| Missing-data window (new) | Fresh MISSING monitor, 60 s window: 3 Beat evaluations inside the window opened 0 incidents; first trigger 66.67 s after creation; exactly 1 incident and 1 trigger after two more cycles; recovery 25.04 s after the first observation; history `TRIGGERED, RESOLVED` |
| Calculations | 4 indicator plus 4 ESG concurrent tasks gave 1 value (8.0) and 1 result in 4.01 s; the revoked task failed with `PermissionDenied`, still 1 value |
| Late collection | Explicit activation; real Modbus TCP request blocked by the simulator (1.52 s to the blocked attempt); watchdog expired 1 run; late result rejected (`FAILED/STALE_RUN`, 0 batches, 0 rows); next poll accepted once (1 batch of 2/2/0, values 55.0 and 7.0) after 22.02 s; ownership matched; deactivation left 0 schedules |
| Scheduler restart | Beat restarted twice around a due slot; 1 run for the slot, SUCCEEDED, 40.1 s |
| Redis outage | Outage window 28.5 s; publication failed after 19.69 s (`RuntimeError` after the retry policy); the durable run was committed |
| Redis recovery | All three workers reconnected 5.48 s after the start; the durably queued run SUCCEEDED 8.04 s later |
| Observability | Baseline, degraded, post-recovery and post-burst snapshots: queue depths, worker pool and task totals, reserved and active tasks, active queues, registered task counts and ping |

**Worker throughput.** Two general workers with concurrency 1 each, the
qualification sizing (production uses 2–8 per group):

| Burst (real production tasks) | Tasks | Completion | Rate | Peak queue depth | Failures |
| --- | --- | --- | --- | --- | --- |
| `evaluate_numeric_rule` | 200 | 14.15 s | 14.1/s | 194 | 0 |
| `calculate_indicator` + `calculate_emissions` | 40 | 12.64 s | 3.2/s | 38 | 0 |
| `dispatch_due_maintenance` | 20 | 0.54 s | 37.0/s | 18 | 0 |
| `generate_report` (10 slots) | 10 | 4.05 s | 2.5/s | 8 | 0 |

Integrity after the bursts:
- incidents unchanged;
- one indicator value and one ESG result;
- work orders unchanged;
- exactly one artifact per report;
- every queue back to 0 immediately after the last burst.

These are capacity observations at qualification sizing, not acceptance
thresholds. No throughput threshold has been approved.

### Database regressions and static gates

| Check | Snapshot | Result |
| --- | --- | --- |
| `-Stage postgres` | `c3c172c` | 144 passed, 2 deselected, 3 subtests passed in 293.68 s; ordinary statement coverage 87% (12,508 statements, 1,660 missed: 86.7%) |
| `-Stage bms-timescale` | `c3c172c` | 1 passed |
| `-Stage timescale` | `c3c172c` | 2 passed (BMS slice and historical hypertable upgrade/ingest on real hypertables) |
| `-Stage migration-upgrade` | `72c9a2e` | 3 passed (below) |
| `uv lock --check`, Ruff lint and format, `git diff --check` | each commit | Passed |
| `manage.py check` | `c3c172c` | No issues |
| `makemigrations --check --dry-run` | `c3c172c` | No changes detected |
| `check --deploy` (production settings) | `c3c172c` | One warning, W004 `SECURE_HSTS_SECONDS`. HSTS is sent by the TLS proxy (`max-age=31536000`) |
| OpenAPI `spectacular --validate --fail-on-warn` | `c3c172c` | No warnings; identical to frozen `v1.14.0-rc.1-comparisons.yaml` apart from the version field. No API surface changed, so no new candidate |

### Migration and upgrade acceptance

`test_upgrade_preserves_operational_state_across_reversal` (new) builds
scenario B through the real services. That state includes:
- historical and latest telemetry;
- maintenance plans and work orders;
- report schedules, runs and artifacts;
- workspace and onboarding revisions.

The test fingerprints every application table by row count and an
order-independent content digest. It then reverses to `configuration.0004`
and upgrades again. Every table is byte-for-byte identical except
`configuration_onboardingrevision`, which reversal drops. That loss is
documented: **reversal is not lossless**.

No migration changed between the last qualified checkpoint `5cd0dac` and
HEAD. Upgrading from it is application-only with an identical schema.

### Backup and recovery (recovery run 1, `72c9a2e`)

Run with `.\scripts\qualify_recovery.ps1` in the disposable
`common-ums-recovery` project. It passed in 215.2 s. Evidence:
`docs/common-ums/evidence/recovery-run-1/`.

The background shell was stopped for host memory pressure after the pass
line, during teardown. Containers had already been removed; the 8
project-labelled volumes and 2 networks were removed manually afterwards.

| Step | Result |
| --- | --- |
| Seed | Scenario B onboarding plus 7 days of telemetry (120,966 rows), 3 private artifacts |
| Logical dump plus `pg_restore --list` | 1.93 s |
| `pg_basebackup` (tar, gzip, WAL fetched) | 4.18 s |
| Writes after the base backup | 726 rows before the target, 126 rows after it |
| WAL archiving | `archive_timeout=60s`; the switched segment was archived 1.0 s after the switch; 11 segments archived, 0 failed |
| Primary loss | SIGKILL |
| PITR (extract, replay to target, promote) | 6.87 s |
| PITR verification | 0 mismatches against the target snapshot. The snapshot covers tenants, organizations, sites, device ownership, onboarding revisions and checksums, report definitions, users, audit events, telemetry content and ownership, and the hypertable. Post-target rows absent; `migrate --check` passed; post-restore onboarding and telemetry writes succeeded |
| Measured PITR RTO (kill to verified) | **20.15 s** for 71 MB |
| Logical restore (TimescaleDB pre/post restore) | 10.37 s, `pg_restore` exit 0, 0 mismatches against the baseline, post-restore writes succeeded |
| Report artifacts | 3/3 restored, SHA-256 identical |

**RPO.** The measured recoverable point was the requested target. All
726 pre-target rows were recovered, and nothing after the target was.
`archive_timeout=60s` encourages segment switching when writes occur.
Transfer delays, failures and backlog can move the recoverable position
further behind. Production RPO requires monitoring and an independent
restore drill using the selected archive storage.

**RTO.** 20 s for 71 MB. A two-hour RTO on production volumes still needs
a restore-rate measurement on representative data size and hardware.

**72-hour edge replay.** The backend side is the idempotent receipt and
event-key deduplication, qualified earlier and again in the replay sweep of
the benchmark. Replay after a restore re-sends observations newer than the
recovery point.

### Reference-workload performance (Gate 4)

Benchmark: `backend/benchmarks/test_reference_workload.py`, run with
`-Stage performance`. It is opt-in, outside the regression of record, and runs
without coverage tracing.

The benchmark:
- onboards a synthetic tenant through the onboarding service (N devices ×
  80 measurements, signed synthetic license);
- converts telemetry to hypertables;
- calls the production `TelemetryIngestionService.ingest` once per device
  poll, as the Modbus/SNMP collector does.

This is a **service-level** ingestion benchmark. It excludes network I/O to
devices, Celery messaging and HTTP. Query latencies are measured through the
primary API router (Django test client) without the TLS proxy or Gunicorn.

Resources:
- Docker Desktop VM with 8 CPUs and 7.45 GiB.
- The qualification PostgreSQL 17.12/TimescaleDB 2.32.1 runs on tmpfs, so
  disk I/O is not representative.
- The runner and the database share the same 8 CPUs.
- Timestamped `docker stats` samples and host free memory are in
  `evidence/performance/docker-stats.log`.

**Defect found and corrected (performance).** The first 50-device run
sustained only 118 observations/s, 0.089 of the reference rate. The median
acknowledgment for one 80-value poll was 5.4 s, and the client spent 388 CPU
seconds in about 340 s.

The cause was `_apply_inserted_rows`: one `get_or_create` plus one `UPDATE`
per inserted observation on the latest-value table, about 160 ORM round
trips per poll. On PostgreSQL it is now one set-based statement per batch.
`DISTINCT ON` takes the newest inserted row per measurement, and
`INSERT … ON CONFLICT … DO UPDATE … WHERE latest.observed_at <
EXCLUDED.observed_at` keeps the never-backwards semantics. Other backends
keep the row-by-row path.

`test_ingestion_counts_duplicates_and_preserves_latest` now also proves a
newer multi-sample batch advances to its newest sample with ownership.
The focused `-Stage ingestion` run passed 17 tests.

| Run (evidence file) | Devices × measurements | Client mode | Observations | Sustained rate | Ratio to 1,333/s | Sweep time (each 30 s interval) | Poll ack p50 / p95 / p99 | Errors |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `benchmark-50.json` (before fix) | 50 × 80 | 8 threads | 40,000 | 118/s | 0.089 | 28–41 s | 5,444 / 6,715 / 7,366 ms | 0 |
| `benchmark-50b.json` (after fix) | 50 × 80 | 8 threads | 40,000 | 401/s | 0.30 | 7.1–13.4 s | 1,418 / 2,513 / 3,057 ms | 0 |
| `benchmark-50c.json` | 50 × 80 | 8 processes | 40,000 | 610/s (≈1,010/s after warm-up) | 0.46 | 3.9–11.6 s | 530 / 4,292 / 5,550 ms | 0 |
| **`benchmark-500.json` (reference)** | **500 × 80** | **8 processes** | **240,000 (6 sweeps of 40,000)** | **1,673/s** | **1.25** | **22.1–25.8 s, 6 of 6 within 30 s** | **341 / 643 / 834 ms** | **0** |

Thread mode shares one interpreter and opens a connection per poll, so it
is a conservative lower bound. Process mode mirrors prefork collector
workers, each with a persistent connection.

The 50-device process-mode p95/p99 include the start-up of each sweep's new
process pool. The 500-device run amortizes that start-up.

The rest of the 500-device run:
- **Idempotent replay.** A full 40,000-observation sweep resubmitted: 0
  inserted, 40,000 duplicates, 0 errors, 19.4 s. This is the backend side of
  72-hour edge replay.
- **Onboarding.** 500 devices with 80 measurements: 51.8 s.
- **History.** Server-side backfill of 201,600 rows (10 devices, 7 days at
  30 s): 10.5 s.
- **Storage.** 441,600 rows give a `telemetry_numeric` hypertable of 200.5 MB
  with indexes and uncompressed chunks, about 454 B/row; the database is
  237 MB.

  As an arithmetic projection only, 115.2 million rows/day uncompressed would
  be about 52 GB/day. Production sizing depends on the TimescaleDB compression
  and retention policies and needs measurement on production storage.
- **Read latency (30 requests each, 500-device dataset):**

  | Query | p50 | p95 | p99 |
  | --- | --- | --- | --- |
  | Latest value (freshness) | 98 ms | 173 ms | 965 ms (first-call outlier) |
  | Consumption, 1 day | 210 ms | 381 ms | 487 ms |
  | Consumption, 7 days | 275 ms | 480 ms | 495 ms |
  | Dashboard widget, 1 day | 294 ms | 468 ms | 503 ms |
  | Dashboard listing | 95 ms | 153 ms | 178 ms |

  All returned 200.
- **Resources.** PostgreSQL peaked at 542% CPU (of 8 CPUs) and about
  870 MiB. Runner RSS was 161 MB. Host free memory never dropped below
  2.08 GB. Client CPU was 437 s, workers included.

Worker, alert, calculation, maintenance and report throughput and queue
backpressure come from distributed run 8 (above).

Limitations:
- The sustained window is 6 back-to-back sweeps (about 144 s of load,
  equivalent to 3 minutes of collection), not a multi-hour soak.
- The database is on tmpfs and shares CPUs with the client.
- The edge HTTP batch API (`/api/v1/edge/v1/…`, 500 observations per batch,
  BACnet) and the TLS/Gunicorn path were not load-tested.
- No acceptance thresholds for latency or throughput have been approved.

**The reference workload is sustained on this workstation at the service
level. Production capacity still requires a soak test on the production
hardware, storage and network.**

On 2026-12-03 the host had 1.75 GiB available, below the requested ~3 GB
headroom, and a later sample fell to 0.99 GiB. No new PostgreSQL,
TimescaleDB, distributed, production stack,
or HTTPS performance result was measured. The expanded numeric and state
regression cases collected successfully and still require execution in the
guarded PostgreSQL stage. Dependency lock, Ruff, Django system checks,
migration autodetection, and strict OpenAPI equality against the frozen
1.14.0-rc.1 contract passed. Django deployment checks emitted
`security.W004` because application HSTS is unset. The production harness
requires an HSTS header from its TLS proxy, pending stack execution.
PowerShell parsing and a mocked pre-existing Docker project check passed.

## Release database regression at `78354d2`

The clean `78354d23ba28fbc300ab1d75955c991fb68c7b78` source snapshot
passed these sequential stages through `scripts/qualify_common_ums.ps1`.
The launcher verified PostgreSQL 17.12 and TimescaleDB 2.32.1.

| Stage | Result | Statement coverage | Pytest time | Exit |
| --- | --- | --- | --- | --- |
| `postgres` | 146 passed, 3 subtests passed, 2 deselected | 87% (12,520 statements, 1,666 missed) | 327.57 s | 0 |
| `bms-timescale` | 1 passed | 49% focused | 67.08 s | 0 |
| `timescale` | 2 passed, 146 deselected | 51% focused | 75.96 s | 0 |

The ordinary run includes the expanded numeric and state cases for
ordering, duplicate events, quality, ownership, and a simulated batch
completion failure that rolls back history and latest values. The
TimescaleDB runs include the mounted collector flow and the historical
hypertable upgrade and ingestion test.

## Distributed release regression at `78354d2`

The isolated distributed launch passed registration, alert concurrency,
worker crash recovery, report authorization revocation, maintenance and
monitoring, calculations, late collection, scheduler restart, and Redis
outage recovery. The late collection phase expired one run, persisted zero
observations and zero batches from the expired result, and accepted two
correctly owned observations from the next valid poll. The mounted BMS
database tests separately exercised collector replay.

The final throughput phase exited 1 after a 240-second timeout waiting
for all ten report runs to succeed. Teardown exited 0. Its timeout did
not record per-run status or error codes, so the failing report state and
root cause are unconfirmed. This run supplies affected collection
evidence but does not replace the full distributed pass at `c3c172c`.

A separate `-ThroughputOnly` rerun used the same application source, with
distinct fixture slots and per-run failure diagnostics. It exited 0 in
346.6 seconds, with clean teardown. All ten report runs succeeded with one
artifact each. All burst queues drained. The measured rates were 9.65 alert
evaluations/s, 2.03 calculations/s, 18.53 maintenance dispatches/s and
2.19 reports/s. Peak depth was 195. The results cover the failed phase in
isolation. They do not establish the cause of the earlier timeout.

## Production stack and distinct application rollback at `78354d2`

The disposable Windows-hosted Linux stack completed in 340.8 seconds and
tore down with exit 0. The application image used Gunicorn and UID 10001.
The TLS proxy validated against the synthetic certificate, served TLS 1.3
and HSTS, and kept database and Redis ports internal. JWT sign-in, scoped
onboarding and repeat apply, worker registration, Beat dispatch, backup
creation and restart checks passed. Compose blocked the empty schema and
the intentionally reversed migration. Explicit reapplication restored
HTTPS readiness.

The API switched to the distinct `72c9a2e` image and back to `78354d2`.
Both image identities, migration checks, HTTPS readiness 200 and tenant
persistence were verified. The previous full-stack switch hit a Docker
HTTP 500. The passing retry switched only the API and proxy and kept
workers running. The backup profile emitted the TimescaleDB continuous
aggregate circular-constraint warning and created a validated dump. See
[production evidence](evidence/production-78354d2.json).

The separate HTTPS performance attempt provisioned 50 synthetic BACnet
collectors through onboarding and activation. One collector completed
verified HTTPS configuration, acknowledgment, 80-point ingestion and
both replay checks. The 50-device setup hit HTTP 429 before entering its
sweep. The collector views use machine credentials but share Django
REST Framework's existing anonymous throttle for the single load
generator source. Its configured rate is 30 HTTP requests/minute.
The requested 50 and 500 device sweeps require 100 and 1,000 batch
requests/minute respectively, before setup or replay. No rate limit
was modified. That attempt exited 1 and its teardown exited 0.

The instrumented single-device rerun accepted 80 observations through
the TLS proxy in 2.280 seconds, or 35.08 observations/s for one request.
Its p50/p95/p99 are all 2,279.95 ms because there was one acknowledgment
sample. An equivalent receipt came back on batch replay, and a new
batch ID with the same events yielded 80 duplicates and zero inserts.
The sampled database size went from 21,354,163 to 21,771,955 bytes,
numeric hypertable indexes from 49,152 to 147,456 bytes, and database
connections from 3 to 4. The HTTPS evidence includes container and
broker snapshots. This is smoke evidence. The 500-device reference and
sustained load have no HTTP measurements.

An authorized HTTPS report request generated an artifact through the
production worker. The download returned the same SHA-256 before and
after restarting the API and operations worker. The anonymous download
returned 401. The [combined smoke run](evidence/https-smoke-78354d2.json)
finished in 318.9 seconds with exit and teardown codes both 0.

## Collector rate isolation at `1f03b1e`

DRF's initial throttling classified requests as anonymous because the
collector service validates the Edge credential inside the endpoint.
Collectors behind a shared source consequently shared one 30/minute
bucket. The collector throttle now distinguishes verified machine
identities while preserving the existing anonymous source budget for
invalid credentials. The operation still verifies the credential under
its transaction lock.

PostgreSQL passed 147 tests and three subtests, with two deselected,
in 293.87 seconds. Ordinary statement coverage displayed 87%
(12,547 measured and 1,667 missed). The new mounted regression checks
independent verified budgets and the shared invalid-source limit.
Strict validation matched frozen OpenAPI 1.14.0-rc.1, and migration
autodetection found no changes.

The [50-device HTTPS run](evidence/https-50-1f03b1e.json) passed on the
same application source. All three 4,000-observation sweeps completed
within the 30-second cadence, in 15.27–15.83 seconds each, at
252.74–261.90 observations/s while active. Each sweep recorded 50
successful requests and zero failures. All 50 stored receipts matched
and all 50 fresh-ID replay batches deduplicated their events. Authorized
private report bytes persisted through the application and worker restart.

### Multi-controller edge admission candidate

At parent `1f03b1e`, with local candidate changes, two focused admission tests passed
in 0.34 seconds using one loopback-only disposable Redis 7 container limited to 64 MiB.
The tests cover Redis reservation across threads, collector and tenant budgets,
cross-tenant isolation, concurrency slot release and an injected store outage.
The mounted BACnet v2 scenarios and cross-process production backpressure remain
unqualified. The workstation preflight was below the 3 GiB minimum.

### Tenant discovery candidate (UI-05)

On 2026-12-07, at parent `f2babaf` with local candidate changes,
`test_tenant_discovery.py`, `test_tenant_scope.py` and
`test_organization_access.py` passed: 22 tests in 28.28 seconds. They ran
against the disposable qualification PostgreSQL on loopback 55432, in the
separate database `common_ums_qual_tenantdisc`. The tests cover single and
multiple tenants, platform administrators, expired, future and revoked
memberships, suspended tenants, inactive and unauthenticated identities,
cross-tenant isolation, denied selection of an undiscovered tenant, header
independence, bounded truncation and the release switch.
`spectacular --validate --fail-on-warn` produced
`v1.16.0-rc.1-tenant-discovery.yaml` without warnings. A structural diff
confirms that every v1.15.0-rc.1 path, operation and component is
unchanged. The full ordinary `postgres` stage has not been rerun on this
change.

### Workspace editor candidate (UI-06)

On 2026-12-07, after `5b363cd` with local changes, the focused run passed
27 tests in 42.06 seconds on the disposable qualification PostgreSQL. The
run covered `test_workspace_editor.py`, `test_workspace.py`,
`test_workspace_templates.py` and `test_tenant_discovery.py`. The editor
tests cover distinct draft and publish revisions and their audit, 409 on a
stale base without persistence, the service-level check under lock,
backend binding validation, denial of non-superusers, non-members and
foreign organizations, organization-only context and the release switch.
OpenAPI v1.17.0-rc.1 validated without warnings and is additive to
v1.16.0-rc.1.

### Operations feeds (UI-07), report storage keys and UI-04 harness

On 2026-12-07, after `c80bb02` with local changes, a focused run passed 45
tests in 91.01 seconds on the disposable qualification PostgreSQL. It
covered these suites:

- `test_operations_feed.py` (7 new tests);
- `test_workspace_editor.py`, `test_workspace.py` and
  `test_workspace_templates.py`;
- `test_tenant_discovery.py` and `test_numeric_alerts.py`;
- `test_maintenance_orders.py`, `test_report_schedules.py` and
  `test_equipment_reports.py`;
- `test_customer_scenarios.py`.

The feed tests cover:

- newest-first authorized alerts with exact totals and bounded truncation;
- the status, severity, lookback, site and site-context filters;
- exclusion of spoofed provenance and out-of-lookback rows;
- grant narrowing to granted sites, and revocation (403);
- denial of non-members, foreign tenants, mixed tenant and organization
  headers, anonymous users and superusers without membership;
- invalid filters (400);
- work-order due ordering and the overdue filter;
- the release switches (404).

`spectacular --validate --fail-on-warn` produced
`v1.18.0-rc.1-operations-feed.yaml` without warnings. A structural diff
shows that every v1.17.0-rc.1 path and component is unchanged; the
candidate adds two paths and two components.

Fix: `ArtifactStorage.save` returned a `str()` relative path. On a Windows
host that produced `reports\<tenant>\<file>`, while readers expect
`reports/<tenant>/<file>`. Successful runs therefore had no downloadable
artifact.
`test_maintenance_orders.py::test_recurring_and_corrective_orders_enforce_scope_and_checklists`
failed identically on a clean `c80bb02` worktree on this host, and passes
after the fix. Linux containers were unaffected.

Browser qualification UI-04 ran against this backend. Setup:

- `config.settings.ui_qualification`: local cache, eager tasks, in-memory
  email;
- the separate database `ums_ui_qualification` on 55432;
- data from `scripts/seed_ui_qualification.py`: synthetic scenario B, a
  synthetic Ed25519 license, synthetic hourly readings, evaluators run
  through the real services, and one threshold alert.

Result: Playwright passed 21 tests and skipped 6 desktop-only tests across
desktop, tablet and mobile. See the frontend `PROJECT_STATE.md`. The full
ordinary `postgres` stage has not been rerun on these changes.

### Ordinary regression and discovery APIs (2026-12-07)

| Run | Snapshot | Result |
| --- | --- | --- |
| `qualify_common_ums.ps1 -Stage postgres` | `f7fb1ec` (clean) | 175 passed, 3 skipped (Redis-only edge admission), 2 deselected, 3 subtests; 87% statement coverage (12,906 statements); 286.8 s |
| `qualify_common_ums.ps1 -Stage bms-timescale` | `f7fb1ec` | 1 passed (BMS collector to scoped telemetry on TimescaleDB 2.32.1) |
| Focused PostgreSQL: `test_discovery.py` (7 new), `test_operations_feed.py` and `test_tenant_discovery.py` | discovery working tree | 24 passed |
| `spectacular --validate --fail-on-warn` (VERSION 1.19.0-rc.1) | discovery working tree | No warnings. A structural diff against v1.18.0-rc.1 shows 0 changed paths and 0 changed components, with 5 paths and 12 components added |

Not run: `qualify_distributed.ps1` and `qualify_production.ps1`. Free
memory was about 3.7 GiB, and the default production project name is held
by an idle stack that this session did not create; see HANDOFF.

UI-12 and the UI-04 rerun with discovery (2026-12-07):

| Run | Snapshot | Result |
| --- | --- | --- |
| Focused PostgreSQL: `test_discovery.py` and `test_workspace_templates.py` | UI-12 working tree | 15 passed (`--basetemp` in the session scratchpad; the default Windows pytest temp directory was not writable) |
| `spectacular --validate --fail-on-warn` (VERSION 1.19.0-rc.2) | UI-12 working tree | No warnings. A structural diff against v1.19.0-rc.1 shows 0 changed and 0 removed operations and components, with 1 operation and 4 components added |
| Frontend UI-04 Playwright, dev server, `DISCOVERY_API_ENABLED=true`, fresh `ums_ui_discovery` database, operator seeded without site-view | backend `46f689b` seed; frontend `da8dc10` | 21 passed, 6 skipped |

Ordinary regression after UI-12..UI-14 (2026-12-07):

| Run | Snapshot | Result |
| --- | --- | --- |
| `qualify_common_ums.ps1 -Stage postgres` | `60b1ec2` | 193 passed, 1 failed. The failure was `test_onboarding_migration`: reversal to `configuration.0004` also dropped the new, empty topology tables, which the byte-for-byte comparison did not expect |
| `qualify_common_ums.ps1 -Stage postgres` | `265badc` (clean; the test now accounts for later empty tables) | 194 passed, 3 skipped (Redis-only edge admission), 2 deselected, 3 subtests; 87% statement coverage (13,955 statements); 294.1 s |
| `qualify_common_ums.ps1 -Stage bms-timescale` | `265badc` | 1 passed |

Still not run: `qualify_distributed.ps1` and `qualify_production.ps1`. The
resource and ownership blocker is described in HANDOFF.

UI-14 tenant administration (2026-12-07):

| Run | Snapshot | Result |
| --- | --- | --- |
| Focused PostgreSQL: `test_tenant_admin.py` | UI-14 working tree | 6 passed |
| `spectacular --validate --fail-on-warn` (VERSION 1.21.0-rc.1) | UI-14 working tree | No warnings. A structural diff against v1.20.0-rc.1 shows 0 changed and 0 removed operations and components, with 11 operations and 19 components added |

Found during UI-14 and fixed before commit: the membership row lock
combined with `select_related` produced `FOR UPDATE` on nullable outer
joins, which PostgreSQL rejects. It now locks only the membership row
(`of=("self",)`).

UI-13 electrical topology (2026-12-07):

| Run | Snapshot | Result |
| --- | --- | --- |
| Focused PostgreSQL: `test_electrical_topology.py` | UI-13 working tree | 4 passed |
| `makemigrations --check` | UI-13 working tree | No changes detected |
| `spectacular --validate --fail-on-warn` (VERSION 1.20.0-rc.1) | UI-13 working tree | No warnings. A structural diff against v1.19.0-rc.2 shows 0 changed and 0 removed operations and components, with 2 operations and 12 components added |

Found during UI-13 and fixed before commit: `read_bms` counts a caller as
authorized when either latest model is readable. An ungranted state
measurement therefore read as `NO_DATA`. Topology now checks the
measurement's own latest grant first and reports `NOT_AUTHORIZED`.

During the discovery work, a defect was found and fixed before commit:
measurement filters applied in separate `.filter()` calls on the
multi-valued `device_model__devices` relation created independent joins.
All device conditions now sit in one `.filter()` call.

### Track E service and protocol integration (2026-12-07)

`tests/test_track_e_integration.py` is opt-in (`UMS_QUALIFY_TRACK_E=1`). It
also needs `EDGE_TEST_DISPOSABLE_REDIS_URL`. The current startup guard
requires 3.40 GiB after PostgreSQL and Redis start, allowing about 400 MiB
for the test above the 3 GiB runtime floor. Monitor available memory on
the host during the run.

**Real boundaries**, all over HTTPS with a synthetic CA and verification
on:
- the license server's online queue, then signed import;
- the collector's `Client`, `Supervisor` and `BACnetIP`, sending v2 batches
  to this backend under shared Redis admission;
- a tenant JWT login and a scoped `latest` read;
- revocation that fails closed while the collector keeps its buffer.

**Stand-ins:**
- a loopback synthetic BACnet device with fixed values `20.5 + instance`;
- vendor approval by the license server's harness;
- no browser.

Components verified on their own: the license server's
`licensing.test_qualification_server` (the TLS queue round trip and
signature verification) passed, with the suite at 23 tests, 3 skipped. The
collector's `tests/test_qualification.py` passed, with the suite at 40
tests. The backend's queue-client unit tests passed (4 tests).
**Executed 2026-12-07 on the source captured by `49a9551`: 1
passed in 37 s.** Environment: qualification PostgreSQL on 127.0.0.1:55432
(test database), a disposable `redis:7-alpine` on 127.0.0.1:56379 (64 MiB,
no persistence), and committed license-server `e07ebb7` and collector
`aa3856c`. Free memory before the run was 4.31 GiB.

Verified by assertion:
1. The submit with the system trust store is refused (an untrusted
   certificate).
2. The submit with the synthetic CA returns `PENDING`.
3. Harness approval, then the poll returns `ISSUED` with sequence 1. The
   Ed25519 signature, installation and tenant were verified on import.
4. Effective features are `bms.edge` and `bms.telemetry`, with collector
   capacity 2.
5. The collector authenticated, retrieved and acknowledged revision N over
   HTTPS. The device answered at least 2 ReadProperty requests and ignored
   none.
6. At least 2 batches were confirmed by validated durable receipts, with
   none quarantined. Redis admission keys for the tenant exist.
7. The stored `BACNET_IP` rows are exactly {20.5, 21.5}, carrying tenant
   provenance.
8. A reader JWT login over HTTPS, then `latest`, returns [20.5, 21.5]. With
   another tenant's header the read is 403.
9. With a per-collector budget of 1, the collector's own buffered batch is
   refused with 429 and `Retry-After`, and nothing is stored.
10. After credential revocation, the collector's sender is `REFUSED`, every
    pending batch is retained, and nothing new is stored.

Defect found and fixed: a TLS verification failure
(`ssl.SSLCertVerificationError` is also a `ValueError`) escaped the queue
client unwrapped. It now reports `VendorUnavailable`.

This is service, protocol and HTTPS integration evidence. **It is not
browser-level or complete product acceptance.**

### 2026-12-10 current-source native PostgreSQL checkpoint

The backend source includes the invitation candidate, the trust/
revocation verifier, and utility report revision discovery. Native Windows
used Python 3.13.17 and the isolated loopback PostgreSQL 17.11 cluster on
55438. The ordinary selection used the supported test runner's marker,
warning gates and coverage targets. The regular Docker/TimescaleDB runner
could not start because the Docker named pipes were inaccessible.

- Ordinary regression produced 217 passed, 1 failed, 4 skipped,
  2 deselected and 3 passing subtests. Statement coverage was 86.83%.
  The one failure was the existing BMS credential-file mode assertion
  (NTFS reports 0666 for the permission bits, the Linux criterion is 0600).
  The assertion was left intact. The 4 skipped cases need real Redis or
  the Track E opt-in. Memory remained at or above 4.51 GiB available.
- The invitation and tenant-administration focus produced 15 passed.
  That includes duplicate concurrent activation serialization, current grant
  recheck, old account compatibility and migration reversal/reapply.
- The licensing focus produced 17 passed with PostgreSQL, including
  monotonic concurrent trust import and local continuity. The vendor's
  PostgreSQL suite recorded 26 passed and included the vendor-to-backend
  signed trust exchange through the isolated verifier subprocess.
- Strict OpenAPI generation for v1.22.0-rc.1 and v1.23.0-rc.1 confirmed
  that previous path and component values are preserved.
- Release PostgreSQL under Linux, mounted and historical TimescaleDB,
  distributed, production deployment, HTTPS load and recovery are open.

### 2026-12-13 production-mode browser qualification

- Snapshots: backend code `4110fab`, UI seed `701d7ab`, frontend `11422b1`
  (spec and record; application code `31ab85a`).
- The backend was served over HTTPS on 127.0.0.1:18443 with a disposable
  loopback CA. The frontend ran with `next build` and `next start`, trusting
  that CA through `NODE_EXTRA_CA_CERTS` and nothing else. TLS was verified
  against the CA, and the system trust store refused it.
- Database: fresh disposable `ums_ui_current` on the native PostgreSQL 17.11
  qualification cluster (55438). The earlier `ums_ui_invitations` database
  is kept unchanged: the new analyst grant conflicts with its onboarded
  role, as onboarding is designed to refuse.
- Every candidate switch was on. Invitation delivery was `manual`, so no
  email or SMS was sent.
- Result: **30 passed, 24 skipped.** The skips are intentional: specs that
  write to the database run once, on desktop.
- New real-backend cases:
  - utility-to-dashboard mapping (UI-12);
  - configured topology for the analyst and an explicit denial for the site
    operator (UI-13);
  - measurement discovery with no BMS-readable device (UI-09);
  - membership revocation during an active session (UI-14). The member's
    next request loses access with no new sign-in.
- Not yet browser-run:
  - the positive measurement selection, which needs a BACnet device;
  - role editing, the audit trail and organization settings;
  - Track E with the browser (Docker and Redis are unavailable);
  - the license-server admin console.
- This is not product acceptance. Milestone B stays open.
