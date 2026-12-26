# Milestone B acceptance report — DRAFT for owner review

Status: **draft**. Milestone B is **not** closed and is not proposed for
closure. One mandatory stage remains open: PERF-01, the 500-device
production-HTTPS performance workload. Until it passes, this report cannot
support formal acceptance. Every other stage below has passing evidence.

Prepared 2026-12-17; harness completed 2026-12-20 (`3fcfd4b`), still unexecuted. Updated the same day after the remaining harnesses
were executed, and again after the final PERF-01 preflight. That preflight
failed and PERF-01 was not run, so this report is **not** submitted for
formal acceptance. Evidence detail is in ACCEPTANCE_MATRIX.md, TEST_STRATEGY.md,
GATE_ACCEPTANCE.md and `Desktop/ums/qualification-evidence/`.

Classification: **Implemented** (code present), **Tested** (automated tests
pass), **Qualified** (passed on real services on disposable infrastructure),
**Blocked**, **Awaiting owner decision**, **Awaiting formal acceptance**.

## Executive summary

All four applications are implemented for the Milestone B scope.

**Qualified:**
- ordinary backend regression (240 passed, 88% statement coverage);
- TimescaleDB;
- licensing (vendor console browser, signed trust and revocation);
- industrial protocols across process boundaries, including selective
  protocol removal;
- distributed workers;
- production deployment;
- production frontend browser suite.

**Qualified on 2026-12-17:**
- current-source recovery (logical, physical, WAL archiving, PITR);
- cross-Gunicorn edge admission;
- production rollback with the rebuilt `d34f240` image;
- browser-level four-application Track E.

**Still open (mandatory):** PERF-01. Two preflights failed on 2026-12-17:
4.71 GiB free, then 5.98 GiB free, against 7–8 GiB needed. A 50-device
harness smoke run was stopped by the launcher's own 3 GiB guard before any
load. PERF-01 has not run.

The launcher was corrected in `204e663` to measure the actual production
configuration. HANDOFF gives an exact Linux procedure for that commit. It
needs owner approval to move the source, and has not been executed;
Linux execution is not qualified.

## Application revisions

| Application | Branch | Revision |
| --- | --- | --- |
| common-ums (backend) | `feature/refactoring` | `204e663` (qualification tooling; Track E at `7ae8d02`). Application code is unchanged since `473ade0`, the regression of record: `git diff 473ade0..HEAD` on `backend/apps`, `backend/config`, `backend/api`, `infrastructure` and the lock files is empty. Later commits are test and qualification tooling |
| ums-platform-frontend | `main` | `cffe9af` (application code unchanged since `4f39f92`; later commits are e2e specs) |
| ums-license-server | `main` | `55283ef` |
| ums-edge-collector | `main` | `9fda14d` |

The owner's uncommitted `backend/config/settings/test.py` modification is
preserved; its diff is empty.

## Defects found and corrected on 2026-12-17 (all in qualification tooling)

| Stage | Defect | Correction | Commit |
| --- | --- | --- | --- |
| Recovery | 9 of 22 record classes were empty in the seed | Seed both acceptance customers, an invitation and signed trust | `cd845e6` |
| Recovery | The seed process refused the platform client host `testserver` | Allowed in the seed process only | `cd845e6` |
| Admission | With 2 gthread threads, the over-limit probe queued behind lock-held requests on one worker and timed out (attempt 1) | Admission mode runs CONCURRENCY + 1 = 5 threads; the production default stays 2 | `ecb5ee8` |
| Admission | Lock holds ran Django processes inside the 768 MiB API container. The API went into memory reclaim, the scenario hung with no timeout, and host memory pressure killed the run (attempt 2) | Holds are psql sessions in the database container; readiness and release are bounded and verified through `pg_stat_activity` | `ecb5ee8` |
| Browser Track E | Dashboard code `track-e` is invalid | `track_e` | `7ae8d02` |
| Browser Track E | Measurements lacked `alert_max_age_seconds` | Declared as 900 s | `7ae8d02` |
| Browser Track E | The report was empty: periods cover closed whole hours, and the readings were in the open hour | Collector delivery is timed before an hour boundary; nothing is backdated or inserted directly | `7ae8d02` |
| Browser Track E | The license showed Grace after the hour wait. The vendor's default validity is 1 h, and the backend was correct | 4 h synthetic license | `7ae8d02` |
| Browser Track E | The withdrawn test expected an "unavailable" page, but correct behavior keeps the still-readable alarm widget | Asserts telemetry regions absent, nav entry removed, no readings, API refusal. The live test now asserts each region and value | `cffe9af` |

| PERF-01 path (review before running) | The benchmark stack ran 2 Gunicorn workers, not the production default of 4 × 2 | Production default by default; `-WebConcurrency`/`-GunicornThreads` only for comparison runs | `204e663` |
| PERF-01 path | The 500-device run used reduced workstation memory limits | Production limits from `compose.production.yml` | `204e663` |
| PERF-01 path (Linux) | The memory guard used a Windows-only call | Reads `/proc/meminfo` on Linux | `204e663` |
| PERF-01 path (Linux) | The secrets work directory was never removed on Linux (hard-coded backslash) | Platform separator | `204e663` |

**Application defects found this session:** none. The earlier collector
defect found by cross-process testing was fixed in `9fda14d`.

**Operational finding:** under the production gthread configuration (2
threads), lock-blocked requests can delay other requests queued on the same
worker. Admission still bounds concurrency. If a deployment expects long lock
waits, it should size `GUNICORN_THREADS` above `EDGE_INGESTION_CONCURRENCY`.
That is an owner decision; production limits were not changed.

## Functional implementation status

| Area | Status | Evidence |
| --- | --- | --- |
| Tenancy, organizations, hierarchical authorization | Qualified | Regression at `473ade0`; browser Track E cross-tenant rejection |
| Identity, sign-in, renewal, CSRF, invitations | Qualified | Browser suite (36 passed); 32 invitation tests; invitations survive restore. Production email provider awaits an owner decision |
| Capability registry and entitlement-driven navigation | Qualified | Regression; browser Track E: nav entry while licensed, removed after withdrawal |
| Dashboards, widgets, trends | Qualified | Browser Track E: collector values 20.5 and 21.5, trend and alarm regions |
| Utility analytics, ESG, indicators | Qualified | Regression; distributed calculations |
| Alerts, notifications, maintenance | Qualified | Distributed; browser Track E: alert raised from collector telemetry and acknowledged by the operator. External delivery not enabled (owner decision) |
| Reports and private artifacts | Qualified | Browser Track E: report run and private download; artifacts identical after restore |
| Electrical topology, tenant administration | Qualified (partial) | Browser. Role editing, audit and settings were not browser-run |
| Release switches | Implemented | New APIs stay default-off and are not enabled automatically |

## Security qualification

| Requirement | Status | Evidence |
| --- | --- | --- |
| TLS 1.3, HSTS, HTTP redirect, TLS 1.1 refused | Qualified | Production runs of 2026-12-17 |
| Non-root runtime (uid 10001), no secrets in image, internal data network | Qualified | Same |
| Schema gate (empty and reversed migration) | Qualified | Same; schema-check exits 1 and the API does not start |
| Tenant isolation and negative authorization | Qualified | Regression; browser Track E visitor and foreign-tenant rejection; admission: wrong token 403, other collector 403, foreign assignment 409 |
| Cross-process edge admission | **Qualified** | See below |
| Owner-only secret files (POSIX 0600) | Qualified | Runner image |

### Cross-Gunicorn admission (2026-12-17)

Command: `qualify_production.ps1 -MultiController -BenchmarkDevices 50
-Admission` (attempt 3).

**Run details:**
- source: `cd845e6` plus the harness changes committed as `ecb5ee8` (content
  identical);
- candidate image: `common-ums:qual-cd845e6` (`22361782c2da`);
- duration: 692 s in total, 476.6 s for the scenarios;
- limits: 12 requests/min, 600 collector observations, 1000 tenant
  observations, concurrency 4.

| Scenario | Result |
| --- | --- |
| Request rate | 12 accepted and 18 limited (429), across 3 worker PIDs; 29.5 s |
| Observation rate | 4 × 200 then 429; a single batch after the quota got 429; 57.1 s |
| Tenant quota | 200 exactly at the limit, 429 beyond it; 60.8 s |
| Leases and commit boundary | 76.5 s. Over-concurrency 429 with Retry-After 1. Expired leases got 503 on late release, leaving 1 in flight. Replacement 200. Replay 200 with one receipt (inserted 1, duplicates 0). Conflicting reuse 409 |
| Worker termination | 175.7 s. PID 8 killed; client 502; the orphaned lease expired after 117.8 s; retry 200 |
| Redis outage | 71.4 s. New request 503 (Retry-After 2); a held request 503 at commit; 2 × 200 after recovery |
| Unauthorized | Wrong token 403, other collector path 403, foreign assignment 409 |

Worker PIDs that served requests: 8 (41), 10 (24), 9 (10), and replacement
229 (4). Evidence, including both failed attempts:
`qualification-evidence/2026-12-17-admission-ecb5ee8/`.

## Licensing qualification

| Requirement | Status | Evidence |
| --- | --- | --- |
| Vendor console: plan, sign, export, renew, revoke, reinstate, online approval, key registration, viewer refusal, audit | Qualified | 15 browser tests at `4169aff` |
| Request, approval, signing and import through the vendor HTTPS queue | Qualified | Browser Track E: request `982a2143…`, sequence 1, features `alerts.monitoring`, `bms.edge`, `bms.telemetry`; the browser shows Valid and BACnet Active |
| Unlicensed protocol rejected | Qualified | Browser Track E: Modbus publication refused ("entitlement"); the browser shows Modbus "Not in the signed license" |
| Signed trust, revocation, reinstatement, online sync | Qualified | Vendor and backend suites; trust state survives restore |
| Continuity: valid, 7-day grace, expired, invalid, revoked, missing; no never-licensed exception | Qualified | Focused PostgreSQL |
| Production signing keys, commercial grace changes, customer licenses | Awaiting owner decision | Outside the authorized scope |

## Industrial protocol qualification

| Requirement | Status | Evidence |
| --- | --- | --- |
| BACnet/IP, Modbus TCP, RTU over TCP, SNMPv3 poll and inform, MQTT (TLS), each across process boundaries over HTTPS | Qualified | `test_track_e_protocols.py` at `a77a55a` and `9fda14d` |
| Selective removal of a previously licensed protocol while the others keep operating | Qualified (cross-process, not browser) | TRK-E02 (`test_track_e_protocols.py`); collector fix `9fda14d`. Browser Track E covers an initially unlicensed protocol and tenant-level withdrawal, and does not claim selective removal |
| Collector buffering, replay, crash integrity | Qualified (accelerated) | 1,080,000-observation accelerated run; no real 72-hour elapsed run |
| Physical serial devices, live equipment | Not qualified | Excluded: no live equipment contact is authorized |

## Four-application browser qualification (Track E)

**Qualified** on 2026-12-17.

**Run details:**
- revisions: backend `7ae8d02`, frontend `cffe9af`, vendor `55283ef`,
  collector `9fda14d`;
- production build `AhSA-RTNR7HNbHOWtNkEY`, compiled from unchanged
  application code;
- duration 2604 s, of which about 35 min is the planned wait for a closed
  reporting hour;
- evidence: `qualification-evidence/2026-12-17-track-e-browser-7ae8d02/`.

**Setup:**
- Vendor onboarding, then license request, approval, signing and import
  through the vendor HTTPS queue.
- Modbus publication was refused.
- BACnet configuration was published and acknowledged.

**Ingestion and alert:**
- The real collector read the BACnet loopback simulator and delivered over
  verified HTTPS: 10 telemetry rows, with 20.5 and 21.5 stored.
- No database inserts were used.
- Alert `TRKE_SUPPLY_HIGH` was raised from the collector reading.

**Playwright `@live`, 6/6 passed:**
- licensing (Valid, BACnet Active, Modbus not licensed);
- dashboard (four named widget regions, values and trend);
- alert acknowledgment;
- history report run and private artifact download;
- a visitor sees neither telemetry nor alerts;
- a foreign-tenant member is refused.

**Replay:** a collect-only run, a direct POST and a send-only run produced
one receipt (inserted 2) with an identical acknowledgment. Stored rows equal
the receipt inserts.

**Revocation:** with the collector credential revoked, delivery was refused
and 3 pending batches were retained durably.

**Playwright `@withdrawn`, 1/1 passed.** After the tenant withdrew its BMS
features:
- the license stays Valid, and BACnet shows "Not enabled for this tenant";
- the nav entry is removed;
- telemetry widgets are absent and no readings are shown;
- the latest-value API refuses (403/404);
- the alarm widget remains.

**Other frontend:**
- The production `next start` browser suite is Qualified: 36 passed and 24
  intentional skips, at `4f39f92`.
- At `cffe9af`, lint, typecheck and 106/106 unit tests pass.
- The final visual redesign is deferred (owner decision).

## Distributed processing qualification

**Qualified** at `5767cee`: 21 of 21 phases.

Coverage:
- worker crash recovery in 2.0 s;
- report revocation;
- escalation;
- maintenance deduplication;
- missing windows;
- concurrent calculations;
- stale-run refusal;
- one run per slot;
- Redis outage with reconnect in 5.5 s;
- throughput bursts.

Not repeated: application code is unchanged.

## Production deployment and rollback qualification

**Requalified on 2026-12-17 with the rebuilt rollback image:**
`qualify_production.ps1 -RollbackImage common-ums:release-d34f240` at
`ecb5ee8`, 405 s.

| Item | Value |
| --- | --- |
| Candidate image | `common-ums:qual-ecb5ee8`, `sha256:f6e1a87acffb592213c185dafdbcef15695e595aa76b8a320416fd15a6a9a3f4` |
| Rollback image | `common-ums:release-d34f240`, `sha256:423aba9266466bba7d93d6c3edb30cc70dabde4164dfc094c9e458c086a60f5a`, rebuilt from `d34f240` with base `ghcr.io/astral-sh/uv@sha256:531f855b…`. Not the earlier qualified `5bc7a32…` image |
| Rollback | Rollback image ready 200; back to the candidate ready 200 |
| Checks | TLS 1.3; TLS 1.1 refused; HSTS; 301 redirect; uid 10001; 4 workers before and after restart; 35 scheduler tasks succeeded; reports not served (404); secrets absent; data network internal; tenant preserved across a database restart (1/1); both schema gates refused |

Evidence: `qualification-evidence/2026-12-17-production-rollback-ecb5ee8/`.
The launcher writes its progress to the host console, so `production.json`
is the complete record of the run.

## Performance qualification

**Blocked, not qualified. No PERF-01 measurements exist.**

PERF-01 workload:
- 500 devices across 5 authenticated collectors of 100 devices each;
- 80 observations per device every 30 s, i.e. 40,000 per sweep (about
  1,333 obs/s), over production HTTPS;
- covering normal, burst, sustained, backpressure, replay, persistence,
  duplicate prevention, latency, resources and worker stability.

Status on 2026-12-17:
- The preflight showed 4.71 GiB free with all qualification services
  stopped, against 7–8 GiB required.
- In the 50-device admission run the production stack alone used about
  1.75 GiB, and its collector worker was at 486 of 512 MiB.
- So PERF-01 was not attempted, and no reduced workload was substituted.

Final preflight on 2026-12-17 at 18:09–18:17:
- PERF-01: 5.98 GiB free; not started.
- 50-device smoke: started at 5.05 GiB; stopped by the launcher guard
  before load.
- Evidence: `qualification-evidence/2026-12-17-perf01-preflight/`.

Prepared for the dedicated host (`3fcfd4b`; RUNBOOK in the transfer package):

| Stage | Purpose |
| --- | --- |
| A | 50-device smoke (Linux paths and sampler) |
| B | 500 devices, 20 sweeps, production default 4 × 2 |
| C | Same workload at 4 × 5, for the comparison |
| D | One continuous run: 30 minutes normal (2,400,000 observations), 5 minutes at 2× (800,000 distinct observations, 2,666.67/s), at least 10 minutes recovery plus a bounded drain |
| E | Admission on Linux |
| F | Recovery with the catalog comparison |

Stage D criteria:
- The normal phase keeps the existing mandatory criteria.
- The overload and recovery criteria were approved by the owner on
  2026-12-20. They are mandatory:
  - backpressure observed, and attributable to the admission quota;
  - zero unexpected errors in overload and recovery;
  - backlog drained within recovery plus 10 minutes; zero pending;
  - exact reconciliation (receipts, offered, database rows) with no
    duplicate records;
  - wrong-token refusal without persistence.
- An infrastructure failure (crash, OOM, restart, worker exit, database,
  Redis or proxy failure) or missing infrastructure evidence fails the run.
  A 503 never counts as backpressure. The rules are in HANDOFF (2026-12-26).
- The client buffers in memory. It does not qualify the collector's
  durable buffer (EDGE-C07, separate). A 24-hour soak is supported but not
  authorized.

Other notes:
- The 1,673 obs/s workstation figure is service mode and does not satisfy
  PERF-01.
- The Linux-compatible launchers have **not** been executed on Linux, so
  Linux execution is not qualified.

## Backup and recovery qualification

**Qualified at the current source** on 2026-12-17, as isolated evidence:
`qualify_recovery.ps1` at `cd845e6`, 164.5 s. Evidence:
`qualification-evidence/2026-12-17-recovery-cd845e6/`.

**Integrity:**
- PITR and logical restores matched on all 121 application tables (82 with
  rows), by row count and content digest.
- All 22 required record classes were present: tenants, memberships, roles,
  invitations, installed licenses, trust snapshots, capabilities, devices,
  endpoints, collectors, assignments, configuration revisions, receipts,
  SNMP trap events, alert rules, instances and occurrences, work orders,
  report definitions, runs and artifacts.
- PITR kept the 968 telemetry rows written before the target and excluded
  the 168 written after it.
- After each restore, a new tenant was onboarded and telemetry was written,
  so sequences advanced and constraints accepted new rows.
- Report artifacts: 5/5 byte-identical.

**WAL archiving:** the segment was archived 1.0 s after the switch; 12
archived, 0 failed; `archive_timeout` was 1 min.

**Timings:**
- PITR RTO 14.31 s, of which replay and promote took 3.85 s;
- logical restore 7.76 s (`pg_restore` exit 0);
- databases of 91 MB and 79 MB.

**Limits of this evidence:**
- The figures are within RPO 15 min and RTO 2 h, but on small databases.
  This is **not** production-sized disaster-recovery evidence. That needs a
  restore-rate measurement on production-sized data, and the production WAL
  target awaits an owner decision.
- There is no catalog-level comparison of constraint and index definitions;
  they are exercised only by the post-restore writes.

## Gunicorn configuration

The production default stays **4 workers × 2 threads**. The admission
qualification used 4 × 5 only so that controlled probes could reach
admission while other requests were deliberately held. That is harness
configuration, not a production recommendation.

No measured comparison exists yet. PERF-01 runs A and B produce one. The
recommendation rule is fixed in advance (HANDOFF step 8): keep 4 × 2 unless
4 × 5 is measurably better with no offsetting memory or database-connection
cost.

`GUNICORN_THREADS > EDGE_INGESTION_CONCURRENCY` is not assumed to give spare
capacity across the whole stack. Database connections (one per thread,
`CONN_MAX_AGE` 60), API memory and other tenants' traffic all count. Any
change to the production default needs owner approval.

## Evidence-gap review

| Gap | Status |
| --- | --- |
| Production-sized disaster recovery | Open. The recovery evidence covers 91 MB databases. Production-sized restore-rate measurement needs owner-approved representative data and host, and the production WAL target decision |
| Direct comparison of restored constraint and index definitions | Implemented in `204e663`: every public constraint and index definition with validity flags, plus sequence position against column maximum. Not executed: its recovery-run preflight failed (4.69 GiB free). It runs on the dedicated host (HANDOFF step 6) |
| Selective protocol entitlement removal | Qualified at TRK-E02 (`test_track_e_protocols.py`, cross-process; collector fix `9fda14d`) and in backend `test_edge_protocol_entitlements.py`. Browser Track E does not demonstrate it, and no browser-specific selective-removal requirement exists in the acceptance matrix |
| Responsiveness at the production-default concurrency | Open, as part of PERF-01: the sampler's scoped-read latency, lock waits and report-during-ingestion under run A, compared with run B |
| Linux launcher compatibility | Open. Linux code paths corrected but never executed |

## Final regression

The ordinary PostgreSQL regression of record is still `473ade0`: 240 passed,
88% statement coverage. Application code, configuration, infrastructure and
lock files are unchanged since then; every change is qualification tooling.
Following the instruction not to repeat unaffected stages, it was not rerun.

On 2026-12-17:
- `ruff check` and `ruff format --check` pass on `backend` and on the
  changed scripts;
- frontend lint, typecheck and 106/106 unit tests pass.

Two older scripts outside the lint gate, `benchmark_multicontroller_https.py`
and `seed_https_benchmark.py` (from `f2babaf`), carry 8 line-length
warnings. They were not changed.

## Resources

- Workstation: 15.4 GiB RAM. A watchdog stopped the qualification containers
  below 3.0 GiB free, and no run that produced evidence breached that floor.
- Free memory at stage start:
  - recovery: above 6 GiB;
  - admission: 6.15 GiB;
  - rollback: about 5.5 GiB;
  - browser Track E: 5.63 GiB (6.23 GiB in the browser phase, 5.87 GiB at
    the end).
- Admission attempt 2 was stopped by Claude Code's host memory-pressure
  handling, caused by the harness defect above. Its orphaned stack was
  captured as evidence and then removed.

## Remaining limitations

- PERF-01 is unqualified (mandatory), so the Gunicorn comparison has no
  measurements.
- The constraint, index and sequence comparison is implemented but not
  executed.
- Linux execution of the launchers is not qualified.
- The Stage D criteria are approved (2026-12-20). The attribution and
  infrastructure gate (2026-12-26) is unit-tested only.
- Image identities used by the 2026-12-14 runs were not recorded. Those of
  2026-12-17 are locked in `infrastructure/qualification/image-lock.json`.
- Recovery evidence is small-scale; production-sized restore rate has not
  been measured.
- Selective protocol removal is proven across processes, not in the browser.
- No real 72-hour elapsed collector run; no physical serial devices or live
  equipment.
- The `configuration.0005` migration reversal is not lossless (documented).
- Role editing, audit and settings administration were not browser-run.

## Production readiness assessment

**Not ready for production acceptance** while PERF-01 is open. All other
mandatory functional, security, licensing, protocol, deployment, rollback and
recovery stages pass. Deployment, cutover, operational migrations and WAL
activation each still need separate owner approval.

## Outstanding owner approvals and decisions

- Approval to move the source to a dedicated Linux qualification host
  (push or bundle) and to run the HANDOFF PERF-01 procedure there. The
  workstation cannot run it.
- Production `GUNICORN_THREADS` sizing against `EDGE_INGESTION_CONCURRENCY`
  (see the operational finding).
- Production WAL storage target, retention, and a production-sized restore
  measurement.
- Production notification provider (email or SMS).
- Production signing-key operations and the customer licensing continuity
  matrix.
- Tenant mapping, RLS and customer cutover decisions.
- Gate 1–4 closure and Milestone B formal acceptance.

## Recommended next action

Run the HANDOFF PERF-01 procedure for `204e663` on a dedicated Linux host.
That covers runs A and B, then admission and recovery for Linux launcher
qualification and the catalog comparison. Then run the final regression at
the resulting source, complete this report and submit it for formal
acceptance.
