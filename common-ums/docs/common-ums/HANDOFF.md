# Common UMS handoff

Milestone A closed at the owner's combined commit `4642582` on
`feature/refactoring`. The same commit passed 104 ordinary PostgreSQL tests
and three subtests at 81% coverage. The earlier successful TimescaleDB
qualification remains the storage evidence for BMS. See
[qualification evidence](TEST_STRATEGY.md). The 112-case PostgreSQL run
qualified the subsequent protocol and rollup working tree. The latest
durable qualified commit is `05f9e55`. Apply the
[master phase execution protocol](IMPLEMENTATION_ROADMAP.md) to subsequent
phase prompts.

## Checkpoint 2026-12-26: Stage D criteria approved; backpressure attribution fix

The owner approved the Stage D scenarios and criteria on 2026-12-20, together
with one narrowly scoped harness correction: infrastructure failures must not
be classifiable as successful backpressure. The correction is committed on
top of `dc963d3` and packaged as transfer package v3; packages `41785f0` and
`dc963d3` are preserved. The candidate is frozen; no further harness changes
are made without runtime evidence or an approved requirement. The production
default stays 4 workers × 2 threads; the configuration decision awaits the
measured Linux results of Stages B and C.

Approved by the owner on 2026-12-20 as mandatory engineering criteria for
Stage D:
- The existing normal-load PERF-01 thresholds are unchanged.
- The full 500-device workload executes, and overload offers twice the
  normal observation rate.
- Expected backpressure occurs, and it is attributable to the intended
  admission mechanism (see the attribution rules below).
- Overload and recovery have zero unexpected errors.
- No authorized, eligible observation is permanently rejected; there is no
  silent loss and there are no duplicate database records.
- Batch identifiers stay stable and receipts stay consistent.
- Every eligible pending observation drains within recovery plus the
  10-minute drain window; nothing is pending at completion.
- Database rows reconcile exactly with insertion receipts. A replayed receipt
  is not an insertion, and duplicate submissions are recorded separately
  (`duplicate_submissions_observations`).
- The wrong-token batch is refused without persistence. Tenant isolation,
  licensing and authorization stay intact; the 3 GiB memory floor stays
  enforced.
- A 503 from an application crash, container OOM, database failure or other
  infrastructure failure is never successful backpressure.

**Attribution rules** (harness, `qualify_production.ps1` and
`perf01_infrastructure.py`):
- The batch endpoint's 429 (DRF `Throttled`) and 503
  (`EdgeAdmissionUnavailable`) share the API error envelope. The DRF handler
  does not serialize the error code, so the envelope, the exact detail text and
  `Retry-After` are the structured markers. Response bodies are not stored.
- A 429 counts as backpressure (`admission_quota`) only when its Retry-After
  points at the end of the admission minute in which it was decided, and an
  upper bound of what that minute had already admitted, plus the batch,
  exceeds a configured limit. The same body comes from the anonymous-source
  throttle, so a 429 that fails either test is `throttle_unattributed`
  (unexpected). A Retry-After 1 refusal following an attempt abandoned within
  the 120 s lease is `admission_concurrency` (expected, but not counted as
  backpressure).
- Stage D has no approved 503 scenario. `EdgeAdmissionUnavailable` also covers
  Redis errors, database `OperationalError`, statement-budget cancellation and
  lease expiry, so any 503 there is unexpected: `admission_unavailable_unapproved`,
  `proxy_or_unknown_503` for HTML, malformed or non-admission bodies, or
  `unattributed_*` when response evidence is missing.
- Every multi-controller run also records, before cleanup:
  - container inspection before and after the load;
  - a live `docker events` stream (oom, die, kill, stop, start, restart,
    health), proven by start and end canary containers;
  - sanitized api, db, redis and proxy logs;
  - the sampler's Gunicorn worker PIDs;
  - readiness after the load.

  Any lifecycle change, OOM kill, restart, health loss, worker exit or
  replacement, database, Redis or proxy failure signature, or failed
  readiness fails the run. Missing evidence fails it closed. Stage E's
  deliberately induced faults run in admission mode and are not subject to
  this gate.

Validation, lightweight only:
- 75 tests pass (the 16 existing and 59 new focused attribution and
  infrastructure cases);
- ruff is clean, and the launcher parses;
- synthetic evidence and quoting checks pass;
- the sanitized output does not trip the evidence packager.

Nothing has executed on a stack. PERF-01 and Milestone B remain open.

## Checkpoint 2026-12-20: PERF-01 harness complete for Linux; transfer package v2

Backend `3fcfd4b` (harness) plus a docs commit. Frontend `cffe9af`, vendor
`55283ef` and collector `9fda14d` are unchanged. The first transfer package
(`qualification-transfer/2026-12-20-common-ums-41785f0`) is preserved. The
new package and its RUNBOOK are in `qualification-transfer/` under the final
backend revision.

**Harness (`3fcfd4b`)**, lightweight validation only; nothing is qualified:
- `-BenchmarkSweeps` up to 2880.
- `-BenchmarkProfile Overload`: normal → 2× → recovery → bounded drain, in
  one continuous run on one stack.
- Retry with stable batch IDs.
- Observation reconciliation, both in the client and against the database.
- Per-phase reports.
- Sampler reports timed from the start of load. Previously its single
  report ran during collector setup.
- `infrastructure/qualification/image-lock.json`.

**Stage D definition** (approved 2026-12-20):

| Phase | Duration | Offered | Rate |
| --- | --- | --- | --- |
| Normal (the 30-minute continuous sustained run) | 60 sweeps × 30 s | 2,400,000 | 1,333.33/s |
| Overload: distinct sweeps every 15 s from the same 500 devices | 5 min (20 ticks) | 800,000 | 2,666.67/s |
| Recovery | ≥ 10 min (20 sweeps), then a drain bounded at 10 min | 800,000 | 1,333.33/s |

Each tick is 80 batches of 500 observations. The total offered is 4,000,000
unique observations.

At the documented reference-run limits (per collector 60 requests and 24,000
observations per minute; per tenant 120,000 observations per minute;
concurrency 2), overload offers 32,000 per collector and 160,000 per tenant
each minute. Admission therefore returns 429 until the next minute.
Theoretical estimate, assuming the server keeps up:
- admitted during overload: about 2,000/s;
- backlog at the end of overload: about 200,000;
- drain at the 8,000/min-per-collector headroom: about 5 minutes.

**Criteria:**
- Existing and mandatory, unchanged: the normal phase passes every PERF-01
  criterion (≤ 30 s per sweep; zero 429, 503 or other errors; no
  `backlog_limit`). Replay returns identical receipts and duplicate-only
  fresh copies. The private report succeeds; teardown 0.
- **Approved 2026-12-20; superseded in detail by the 2026-12-26 checkpoint**
  (only quota-attributed 429s count as backpressure):
  - the overload phase produces at least one 429 or 503;
  - overload and recovery have no unexpected status and no refused batch;
  - the backlog clears within the recovery phase plus the drain limit;
  - final pending is 0;
  - reconciliation is exact: receipts inserted = offered unique = database
    rows gained;
  - the wrong-token batch is refused and has no receipt.
- Missed intervals in overload and recovery are reported but are not
  gating.

**Engineering qualification, not an operational soak.** The client is
synthetic and buffers in memory. It does not qualify the independent
collector's durable buffer, which is EDGE-C07 (accelerated, qualified
separately). A 24-hour soak (`-BenchmarkSweeps 2880`) is supported but is
not authorized.

## Checkpoint 2026-12-17 (night): PERF-01 preflight failed; Linux procedure ready

Backend `204e663` (frontend `cffe9af`, vendor `55283ef` and collector
`9fda14d` unchanged).

Preflights:
- PERF-01: 5.98 GiB free, against 7–8 GiB needed. Not started.
- Recovery rerun for the new catalog check: free memory fell to 4.69 GiB,
  against about 5.3 GiB needed. Not started.
- 50-device harness smoke: started at 5.05 GiB. The launcher's own 3 GiB
  guard stopped it before load. Teardown 0. Not performance evidence.

Evidence: `qualification-evidence/2026-12-17-perf01-preflight/`. Chrome
(a "New Tab") and a Remote Desktop session were open and were not closed.

`204e663` corrects the PERF-01 path before its first real run:
- production default of 4 workers × 2 threads (it had run 2 workers);
- production memory limits for the 500-device run;
- Linux memory guard;
- Linux cleanup of the secrets work directory;
- new sampler measurements;
- recovery comparison of constraint, index and sequence definitions.

Next action: the "PERF-01 on a dedicated Linux host" procedure below, after
the owner approves moving the source.

## Checkpoint 2026-12-17 (evening): remaining harnesses executed

Revisions: backend `7ae8d02`, frontend `cffe9af`, vendor `55283ef`, collector
`9fda14d`. Application code is unchanged since `473ade0`. The owner's
empty-diff `test.py` change is preserved. All four stages below passed;
PERF-01 is the only mandatory stage still open. Full results are in
MILESTONE_B_ACCEPTANCE_REPORT.md.

| Stage | Command | Result | Evidence (`Desktop/ums/qualification-evidence/`) |
| --- | --- | --- | --- |
| Recovery and PITR | `qualify_recovery.ps1` at `cd845e6` | Passed, 164.5 s. 121 tables identical; 22/22 classes; PITR RTO 14.31 s; post-target rows excluded; artifacts 5/5 | `2026-12-17-recovery-cd845e6` |
| Cross-Gunicorn admission | `qualify_production.ps1 -MultiController -BenchmarkDevices 50 -Admission` at `cd845e6` + `ecb5ee8` | Passed (attempt 3), 692 s; 7/7 scenarios on worker PIDs 8, 9, 10 and 229 | `2026-12-17-admission-ecb5ee8` |
| Production with rebuilt rollback image | `qualify_production.ps1 -RollbackImage common-ums:release-d34f240` at `ecb5ee8` | Passed, 405 s. Rollback `sha256:423aba92…` ready 200; candidate `sha256:f6e1a87a…` ready 200 | `2026-12-17-production-rollback-ecb5ee8` |
| Browser Track E | `pytest tests/test_track_e_browser.py` (opt-in) at `7ae8d02`, frontend `cffe9af` | Passed, 2604 s: 6/6 `@live`, replay, revocation, 1/1 `@withdrawn` | `2026-12-17-track-e-browser-7ae8d02` |
| PERF-01 | not run | Preflight failed: 4.71 GiB free with everything stopped, 7–8 GiB needed | — |

Defects corrected, all in tooling; no application defect was found:
- Admission threads: `GUNICORN_THREADS=5` in admission mode only.
- Admission lock holds moved to psql in the database container, bounded
  (`ecb5ee8`).
- Recovery seed coverage (`cd845e6`).
- Track E dashboard code, alert age, hour-aligned delivery and license
  validity (`7ae8d02`).
- Withdrawn-state browser assertions (`cffe9af`).

Operational finding for the owner: with 2 gthread threads, lock-blocked
requests delay others queued on the same worker. Size `GUNICORN_THREADS`
above `EDGE_INGESTION_CONCURRENCY` if long lock waits are expected.

Browser Track E notes:
- Run it with at least 1 h before a working deadline. It waits for the next
  hour boundary so the report covers a closed hour.
- `UMS_TRACK_E_FRONTEND_BUILD=0` reuses an existing `.next` build.
- In Git Bash, `unset VIRTUAL_ENV` first.

Next action: PERF-01 on a host with 7–8 GiB free (see "PERF-01 on a
dedicated Linux host" below; the Linux procedure has not yet been executed).
Then complete the acceptance report.

## Checkpoint 2026-12-17 (afternoon, superseded): harnesses written, heavyweight stages blocked

Revisions: backend `7d63ad5`, frontend `8b7ce50`, vendor `55283ef`, collector
`9fda14d`. The owner's empty-diff `test.py` change is preserved.

- Recovery and PITR were attempted at `8c6a14b` and did not complete:
  - free memory fell from 4.65 to 2.45 GiB in about 6 s while the runner
    installed dependencies into the `venv` volume;
  - the watchdog and I stopped the `common-ums-recovery` containers, and the
    script tore down its own project (exit 137);
  - no recovery evidence exists for the current source.
- `c0e2738` extends `scripts/recovery/driver.py`. Restores now compare a row
  count and content digest of every application table, and record per-class
  counts:
  - licensing and trust, capabilities, roles and invitations;
  - endpoints, collectors, revisions and receipts;
  - SNMP events, alerts, work orders and reports.

  The seed adds a collector, an acknowledged revision, receipts and trap
  events. Not yet executed.
- Browser Track E harness implemented, statically validated, not executed:
  - backend `7d63ad5`: `tests/test_track_e_browser.py`, opt-in with
    `UMS_QUALIFY_TRACK_E_BROWSER=1`;
  - frontend `8b7ce50`: `e2e/track-e.spec.ts`, 6 `@live` tests and 1
    `@withdrawn` test;
  - ruff, pytest collection, ESLint, `tsc` and Playwright listing pass.
  - Procedure: frontend `e2e/README.md`, section "Track E browser acceptance".
- Rollback image `common-ums:release-d34f240`, recorded:
  - image ID `sha256:423aba9266466bba7d93d6c3edb30cc70dabde4164dfc094c9e458c086a60f5a`;
    config created 2026-12-14T10:41:18Z (layers reused from the build cache);
  - base image `ghcr.io/astral-sh/uv@sha256:531f855bda2c73cd6ef67d56b733b357cea384185b3022bd09f05e002cd144ca`,
    the digest pinned in `infrastructure/docker/Dockerfile.production` at
    `d34f240`;
  - this is **not** the qualified image `5bc7a32…`. Requalify the rollback
    with it before citing rollback evidence for it.
- Chrome was not closed. Its only window ("Write project review") may hold
  unsaved work, so owner confirmation is pending.

Incremental memory per stage, over the 3 GiB floor:

| Stage | Peak need | Notes |
| --- | --- | --- |
| Recovery and PITR | ≥ 2.3 GiB | Peak is the dependency install into a fresh volume; the restored server adds ~0.3 GiB later |
| Cross-Gunicorn admission | ~2.2 GiB | Production stack, 4 workers |
| Browser Track E | 1.5 GiB (build), then 1.2 GiB | Plus PostgreSQL and Redis containers (~0.3 GiB) |
| PERF-01 | ≥ 4–5 GiB | Production stack plus 5 collector drivers; 7–8 GiB free |

Free memory with no containers of this session running ranged from 3.1 to
4.7 GiB this afternoon, so none of the stages above fits.

Browser Track E prerequisites:
- qualification PostgreSQL (`-Stage` launcher database, loopback 55432);
- the dedicated empty Redis `redis://127.0.0.1:56379/0` (Redis 7, no
  persistence, 64 MB);
- `npm ci` and `npx playwright install chromium` in the frontend.

Then:
`UMS_QUALIFY_TRACK_E_BROWSER=1 EDGE_TEST_DISPOSABLE_REDIS_URL=redis://127.0.0.1:56379/0 UMS_TRACK_E_EVIDENCE=<private dir> pytest tests/test_track_e_browser.py`.

### PERF-01 on a dedicated Linux host (procedure for `204e663`; superseded by the transfer-package RUNBOOK for `3fcfd4b`+)

PERF-01 stays open until this produces passing evidence. The Linux code paths
of the launchers have never run, so Linux compatibility is **not qualified**
either. The first run is also its qualification.

Use a disposable host only, and never point it at an operational database.
Moving the source to that host needs owner approval, because the commits are
local only: either a push of `feature/refactoring`, or a `git bundle` copied by
the owner.

**1. Host:**
- x86-64 Linux with no other workload;
- RAM: at least 16 GiB; 32 GiB recommended. At the production defaults the
  memory limits add up to about 8.8 GiB (db 4g, api 1g, four workers at
  768m, redis 512m, beat 256m), plus the load driver and sampler;
- CPU: at least 4 vCPU; 8 recommended. Disk: 40 GB free;
- software: Docker Engine with Compose v2 (the user in the `docker` group),
  PowerShell 7 (`pwsh`), `uv`, `curl`, `git`.

**2. Source:**
- From the owner's bundle:
  `git clone common-ums.bundle common-ums && cd common-ums && git checkout 204e663`
  (or a later documentation commit on top of it).
- Record `git rev-parse HEAD`.

**3. Images:**
- `docker pull timescale/timescaledb:2.32.1-pg17 redis:7-alpine nginx:1.27-alpine`;
- `docker pull ghcr.io/astral-sh/uv@sha256:531f855bda2c73cd6ef67d56b733b357cea384185b3022bd09f05e002cd144ca`.

**4. Run A, the production default (4 workers × 2 threads).** This is the
acceptance run:
```
mkdir -p ~/perf01
pwsh ./scripts/qualify_production.ps1 -MultiController -BenchmarkDevices 500 \
  -BenchmarkSweeps 20 -EvidenceDirectory ~/perf01/w4t2 | tee ~/perf01/w4t2.log
```

**5. Run B, the comparison (4 workers × 5 threads).** Same command, plus
`-WebConcurrency 4 -GunicornThreads 5`, with `-EvidenceDirectory ~/perf01/w4t5`.
Run it only after run A has torn down.

**6. Linux launcher qualification on the same host:**
- `pwsh ./scripts/qualify_production.ps1 -MultiController -BenchmarkDevices 50 -Admission -EvidenceDirectory ~/perf01/admission`;
- `pwsh ./scripts/qualify_recovery.ps1 -EvidenceDirectory ~/perf01/recovery`.
  This is the first run of the constraint, index and sequence comparison.

**7. Pass criteria.** These are the existing ones from
`benchmark_multicontroller_https.py` and the prior procedure. None were
added after seeing results, and production limits stay unchanged:
- every sweep starts on its 30 s cadence: no `backlog_limit` line, and
  `missed_intervals_so_far` stays at 0;
- every request succeeds with accepted = inserted = its observation count.
  That is 40,000 per sweep (`offered` 40,000, `offered_per_second`
  1,333.33), with zero 429, 503 or other errors;
- replay after 61 s: `matched_receipts` and `duplicate_only_batches` both
  equal the batch count;
- the private report after the load succeeds;
- the launcher exits 0 with teardown 0.

Recorded for the comparison and the report: per-sweep throughput and
acknowledgment p50/p95/p99 in `https-benchmark.json`, and
`sampler-500-summary.json`, which holds:
- container and per-worker CPU and memory;
- DB connections, active sessions and lock waits;
- WAL generated, database and index growth;
- Redis memory and ops/s;
- host CPU and memory;
- scoped-read latency and failures;
- report-during-ingestion time.

**8. Gunicorn recommendation rule.** Keep 4 × 2 unless run A fails a pass
criterion that run B passes, or run A's scoped-read p95 or
report-during-ingestion time is materially worse with no offsetting cost
(memory, DB connections) in run B. Any change to the production default needs
owner approval.

**9.** Copy `~/perf01` to `qualification-evidence/<date>-perf01-<commit>` on the
owner's machine, and record the results in TEST_STRATEGY, ACCEPTANCE_MATRIX
and the acceptance report.

## Resumed 2026-12-17: still blocked on memory

- Repositories unchanged since `aea0736`. The owner had removed every Docker
  image, container and volume. The pinned images were pulled again, and
  `common-ums:release-d34f240` was rebuilt from a detached worktree of
  `d34f240`; it has a new image ID and the same source.
- 3.3–3.6 GiB free with VS Code, Chrome and Edge WebView components open, so
  every remaining stage would breach the 3 GiB floor:
  - production stack with 4 workers: ~2.2 GB;
  - browser Track E: ~1.2–1.5 GB.
- Draft acceptance report: `MILESTONE_B_ACCEPTANCE_REPORT.md`, not for
  closure.

## Suspended 2026-12-14: resume sequence

Owner decision: do not interrupt SecureVision AI development. Its VS Code
window, Codex and Claude sessions, browser, webcam relay and Docker
containers stay running.

Resume only after the owner confirms that resources are available (7–8 GiB
free) or provides a dedicated host. Keep the 3 GiB runtime floor, and start
the memory watchdog only immediately before a heavyweight stage. Preserve
production stack resource limits, `Desktop/ums/qualification-evidence/` and
the image `common-ums:release-d34f240`. Rebuild that image from `d34f240` if
Docker is cleaned.

1. `.\scripts\qualify_production.ps1 -MultiController -BenchmarkDevices 50
   -Admission`. Pipe stdout only through `Tee-Object`, with no `*>&1`.
2. Fix demonstrated harness or application defects without weakening
   assertions. Confirm that several Gunicorn worker PIDs served the requests
   and that every rate, concurrency, lease, rollback, Redis and
   authorization scenario passes.
3. PERF-01: `-MultiController -BenchmarkDevices 500 -BenchmarkSweeps 20` (5
   collectors, 100 devices each, 80 points, 30 s cadence), covering
   sustained load, replay and backpressure.
4. `.\scripts\qualify_recovery.ps1` (backup, restore and PITR; RPO 15 min,
   RTO 2 h).
5. Browser-level four-application Track E.
6. Update ACCEPTANCE_MATRIX with exact revisions and measured results, then
   prepare the Milestone B acceptance report for owner review.

## Checkpoint 2026-12-14 (night): cross-Gunicorn harness written, not run

- `67fa3a1` adds `qualify_production.ps1 -MultiController -BenchmarkDevices 50
  -Admission`, driving `scripts/qualify_edge_admission.py`. It covers:
  - rate, observation and tenant quotas across four Gunicorn workers;
  - concurrency, lease expiry, late release and the commit boundary;
  - worker SIGKILL and a Redis outage during ingestion;
  - duplicate, conflicting and unauthorized batches.

  Worker PIDs come from a harness-only access-log format. It has **not been
  executed**: expect first-run fixes.
- Run it first, then PERF-01 (`-BenchmarkDevices 500 -MultiController
  -BenchmarkSweeps 20`), `qualify_recovery.ps1` and browser-level Track E.
- Blocker: 1.6–2.6 GiB free with no Common UMS containers running. The
  securevision-ai VS Code window (with active Codex and Claude sessions) and
  the securevision Docker projects belong to active development and were not
  stopped. The Chrome window holds an in-progress page and was left open. The
  owner's target before the performance stage is 7–8 GiB free.

## Checkpoint 2026-12-14 (evening): distributed and production qualified

- Distributed: `qualify_distributed.ps1` at `5767cee` passed all 21 phases
  uninterrupted (see ACCEPTANCE_MATRIX). Evidence is in
  `Desktop/ums/qualification-evidence/2026-12-14-distributed-5767cee`.
- Production: `qualify_production.ps1 -RollbackImage
  common-ums:release-d34f240` at `7aea653` passed in 307 s, including the
  distinct-release rollback to `d34f240` and back. Evidence is in
  `Desktop/ums/qualification-evidence/2026-12-14-production-7aea653`.
  - The rollback image was built from a detached worktree of `d34f240`. It
    changes four application files and has no migration difference. Rebuild
    it after any Docker cleanup.
- PERF-01 (`-BenchmarkDevices 500 -MultiController -BenchmarkSweeps 20`) is
  **not run**.
  - The production stack alone (1 GiB database, four 512 MiB workers,
    768 MiB API, Redis, Beat) took free memory from 4.5 GiB to below the
    3 GiB floor before the first sweep.
  - The watchdog recorded the breach, then Claude Code's memory-pressure
    guard stopped the run. The project was removed, and no other Docker
    workload was running.
  - With no containers running, 3.0 GiB is free. The remaining heavyweight
    stages need about 7 GiB free: more host memory, or fewer desktop
    applications.
- Not yet covered by any harness at the current source:
  - cross-Gunicorn rate enforcement, the concurrency lease and Redis outage
    recovery on the production stack. The in-process Redis tests are in
    `tests/test_edge_admission.py`; the distributed Celery broker outage
    passed.
  - Recovery (`qualify_recovery.ps1`) and browser-level Track E.

## Checkpoint 2026-12-14 (later): protocol wire run done, distributed blocked

- Source: backend `919674d` (tests at `a77a55a`), frontend `4f39f92`,
  license server `55283ef`, collector `9fda14d`.
- Cross-process protocol qualification passed (1 test, 180 s):
  `backend/tests/test_track_e_protocols.py`, opt-in with
  `UMS_QUALIFY_TRACK_E=1`, an empty disposable Redis in
  `EDGE_TEST_DISPOSABLE_REDIS_URL` and the `eclipse-mosquitto:2.0` image.
  - Backend-published Modbus TCP, RTU over TCP through a gateway, SNMPv3
    polling, SNMPv3 informs and MQTT over verified TLS are read by
    `ums_edge.protocol_qualification` in a separate process and delivered
    over HTTPS.
  - MQTT is refused without `edge.mqtt`, a foreign tenant is refused,
    unsupported options are refused, and a repeated inform is stored once.
  - Removing one protocol entitlement stops only that protocol; revocation
    keeps pending batches.
  - Run each Track E test in its own invocation: each needs an empty Redis,
    and admission keys expire after about 60 s.
- Defect fixed by collector `9fda14d`: a 403 on any batch used to stop all
  delivery. The supervisor now probes the configuration route. When the
  credential is still accepted, it quarantines (never deletes) the refused
  assignments' groups, retires their collection and re-queues the rest at
  the same FIFO position in one transaction. A refused credential or an
  undecided probe still fails closed. Collector suite: 61 tests OK.
- Distributed (`qualify_distributed.ps1`) at `a77a55a` is **incomplete, not
  passed**.
  - The first attempt failed at startup: the launcher merged stderr with
    `*>&1` under PowerShell 5.1.
  - The second attempt passed ten phases, `verify` through `maintenance`.
    Host memory pressure then stopped it, after unrelated Docker projects
    started during the run. Its disposable project was removed with
    `down -v`.
  - Rerun from a clean project. Pipe stdout only, as in
    `.\scripts\qualify_distributed.ps1 | Tee-Object -FilePath $log`, and do
    not use `*>&1` or `2>&1`.
- Blocker: 2.96 GiB free with the unrelated `securevision` project
  running. Another session is actively developing and verifying it, so it
  was not stopped. The owner's target is 5–6 GiB free before heavyweight
  stages, with a 3 GiB runtime floor.

Next executable actions, in order, each needing that headroom:
`qualify_distributed.ps1` (a full uninterrupted run); `qualify_production.ps1`
with the distinct-release rollback, cross-Gunicorn rate enforcement,
concurrency lease and Redis outage; PERF-01 over HTTPS (5 collectors, 500
devices) with sustained load and backpressure; `qualify_recovery.ps1`
(RPO 15 min, RTO 2 h); browser-level Track E.

## Checkpoint 2026-12-14: database, Track E and console qualification

- Source: backend `473ade0`, frontend `4f39f92`, license server `55283ef`,
  collector `214f699`.
- `qualify_common_ums.ps1` stages, run sequentially under a host
  memory watchdog (3 GiB floor) with a periodic page-cache drop inside the
  Docker VM:
  - `postgres`: 240 passed, 5 skipped, 88%;
  - `bms-timescale`: 1 passed;
  - `timescale`: 2 passed, 245 deselected.
  The lowest free memory recorded was 4.32 GiB.
- Track E (`UMS_QUALIFY_TRACK_E=1`, fresh `redis:7-alpine` on 56379): 1
  passed in 48 s, using the disposable project database on 55432.
- Browser tests:
  - main app: 36 passed, 24 skipped;
  - vendor console: 15 passed, including the new revoke and reinstate
    console action.
- Docker resources were deleted by the owner on 2026-12-14. The pinned
  images were pulled again, and the qualification project was recreated by
  the launcher.

Next executable actions (superseded by the later checkpoint above): the
per-protocol cross-process wire run; `qualify_distributed.ps1`; `qualify_production.ps1`,
including the distinct-release rollback; PERF-01; recovery; and browser-level
Track E.

## Checkpoint 2026-12-13: protocol integration and continuity

Commits: `f266072` (protocol entitlements and endpoint publication), `92af307`
(SNMP events), `0555274` (continuity policy), `d34f240` (entitlement
visibility). Contracts are `openapi/v1.24.0-rc.1`, `rc.2` and `rc.3`, all
additive over `v1.23.0-rc.1`. The new default-off switches are
`EDGE_PROTOCOL_ASSIGNMENTS_ENABLED` and `TENANT_ENTITLEMENTS_API_ENABLED`.
`LICENSE_EXPIRY_GRACE_DAYS` now defaults to the approved 7 days.

- Publish a commissioned non-BACnet endpoint with
  `manage.py configure_edge publish-endpoint --collector C --endpoint E`. The
  tenant must select the protocol feature and the signed license must grant
  it.
- The continuity policy is defined in `apps/licensing/continuity.py` and
  documented in `LICENSING_ARCHITECTURE.md`.
- Focused evidence on native PostgreSQL 17.11 (port 55438): 166 passed,
  4 skipped across the 40 affected test files.

Next executable actions, in order:

1. Rerun the full browser suite. The UI servers were stopped for low memory.
   Investigate the `ui04` analyst overview with no `kWh` value on tablet and
   mobile.
2. Vendor console browser coverage for protocol entitlement selection,
   signing, review, revocation and reinstatement (directive item 6).
3. Once the owner approves starting Docker: Track E with
   `UMS_QUALIFY_TRACK_E=1`, the cross-process protocol wire run, the full
   ordinary regression (≥85%), TimescaleDB, distributed, deployment, load,
   and the Linux POSIX 0600 check.

## Organization mapping workflow

On a qualified disposable database, inventory with
`python backend/manage.py map_organizations --inventory`. Build a JSON array
with one row per unmapped organization. Each row carries the public UUID
fields `organization_id` and `tenant_id`. Preview with
`python backend/manage.py map_organizations --mapping reviewed-map.json`.
Applying that file additionally requires `--apply --actor ADMIN_UUID`.
Platform administrators can create tenants in Django admin and run
`python backend/manage.py set_tenant_membership --tenant TENANT_UUID --user USER_UUID --actor ADMIN_UUID --status ACTIVE`.
Lifecycle changes through this command are audited. Ordinary domain API
requests require `X-Tenant-ID`, and resource routes also require
`X-Organization-ID`. They accept the optional `X-Site-ID` and
`X-Location-ID` headers where applicable. Plan client rollout and initial
membership provisioning before operational activation.

## Durable qualification checkpoint

Owner commit `05f9e55` includes the 37 protocol/rollup paths and the
30 indicator/operations paths. Ordinary PostgreSQL and the focused mounted
BMS TimescaleDB workflow passed. See [test strategy](TEST_STRATEGY.md).

## Configuration and API contracts

- Publish a catalog JSON document with
  `python backend/manage.py configure_capabilities catalog.json --actor ADMIN_UUID`.
  A publication contains `modules` and `features` arrays of objects. Each
  object has `code` and `label`. Features include `module` and may include
  `permissions`. Both accept a `dependencies` array of codes.
- Set one tenant's selections with the same command and `--tenant TENANT_UUID`.
  In this mode both arrays contain codes. The platform-admin
  `PUT /api/v1/capabilities/tenants/<tenant UUID>/` uses the same payload.
- Import offline BACnet points with
  `python backend/manage.py import_bacnet_inventory points.json --actor ADMIN_UUID --tenant TENANT_UUID --controller CONTROLLER_UUID`.
  Each row has integer `object_type`, `object_instance`, `property_identifier`
  and string `name`. Existing point bindings survive imports.
- The gated `POST /api/v1/reports/runs/` accepts `definition_id`, `output_format`
  and `parameters`. Poll the requester-owned `GET /api/v1/reports/runs/<run UUID>/`
  for the report state and authorized artifact UUID.
  `GET /api/v1/reports/artifacts/<artifact UUID>/` streams an
  authorized local artifact and audits access. Both require tenant and
  organization headers and an organization-wide grant. Keep
  `REPORT_STORAGE_ROOT` private and shared by web and report workers.
  Legacy artifacts require a separate reviewed migration. S3 download
  remains pending.
- `python backend/manage.py license_installation` prints or establishes the
  stable vendor enrollment UUID. The import service accepts client-configured
  Ed25519 public keys, a canonical signed payload and the expected tenant.
  Use `license_exchange --submit` and `--poll` with
  `LICENSE_VENDOR_QUEUE_ENDPOINT` for vendor HTTPS activation or renewal.
  `--sync` is deprecated and gated off (see LICENSING_ARCHITECTURE). The platform-only status route remains behind its qualification switch.

- Save a workspace draft or publish a new immutable organization revision with
  `python backend/manage.py configure_workspace workspace.json --actor ADMIN_UUID --organization ORGANIZATION_UUID`.
  Add `--publish` to publish. The document contains explicit navigation trees
  and dashboards with device and metric public UUIDs. See the validation
  contract in the workspace service. The primary routes and switches are listed in
  API_INVENTORY.
- The BMS history source `bms.device_history.v1` requires the report definition
  to declare `device`, `metric`, `start` and `end` parameters. Requests and
  downloads require organization-wide report and entitled telemetry permissions.
  Reports fail when the selected period yields more than 500 readings.

## Additional platform workflows

- Export a versioned offline activation or renewal request with
  `python backend/manage.py license_exchange --actor ADMIN_UUID --tenant TENANT_UUID --export`.
  Use `--import-response response.json` to install the vendor response, or
  `--status` to inspect local validity. Trust keys come from installation
  settings. The response supplies only version, payload and signature.
- Use `python backend/manage.py configure_environmental_workspace bindings.json --actor ADMIN_UUID --organization ORGANIZATION_UUID --device DEVICE_UUID`.
  Bind supported environmental roles to device-model metric UUIDs. Add
  `--publish` only to replace the currently published workspace definition
  with the generated environmental workspace. The default saves a draft.

- Use `configure_workspace utility.json --utility-template --actor ADMIN_UUID --organization ORGANIZATION_UUID`
  to render a draft utility dashboard. The JSON object has `label` and
  `measurements`, with `code`, `label`, `kind`, `device` and `metric` in each
  binding. Supported kinds are `consumption` and `peak_demand`. Use
  `--publish` to replace the currently published workspace definition.

- Use `configure_bacnet controller.json --actor ADMIN_UUID --tenant TENANT_UUID --device DEVICE_UUID`
  and add `--apply` after review. The manifest contains controller settings and
  BACnet point identifiers with names and device-model metric UUIDs.
- Use `configure_equipment asset.json --actor ADMIN_UUID --tenant TENANT_UUID`
  and add `--apply` to link the referenced device and reusable template to
  a utility system in its site. The manifest includes `device`, `template`
  and a `system` object with `code`, `name`, `utility` and nullable `location`.
  Create the template, shared profile, device and location through platform
  administration first. A newly staged collection assignment is inactive.

- Templates can declare `measurement_roles`, keyed by role code with
  `required`, `semantic` and `unit`. Use null for state units. An equipment
  manifest can supply a `measurements` object keyed by those roles. Each
  binding uses the public UUIDs `device` and `metric`. Devices share the
  equipment's site and its explicit system location when set. Existing
  bindings and role definitions need reviewed replacements when they change.


## ESG and operations candidate source checkpoint

Commit `1f25cf860b8ef68e384543cfb412daae4366dff0` on `feature/refactoring`
contains exactly the 68 reviewed paths listed below relative to `05f9e55`.
On Windows, follow the [PowerShell qualification workflow](TEST_STRATEGY.md#native-windows-qualification).
The first stage covers the candidate migrations, including the PostgreSQL
concurrency test. The second covers shared workspace and private reporting
paths on mounted TimescaleDB. The telemetry hypertable conversion is unchanged.
See the test strategy for qualification results.

```bash
bash scripts/qualify_common_ums.sh postgres &&
bash scripts/qualify_common_ums.sh bms-timescale
```

The original staging sequence below records the 68-path source inventory
for the candidate transfer from `05f9e55`.

```bash
git add -- \
  backend/api/urls.py \
  backend/api/v1/analytics_dashboards.py \
  backend/api/v1/emissions.py \
  backend/api/v1/notification_inbox.py \
  backend/api/v1/numeric_alerts.py \
  backend/api/v1/work_orders.py \
  backend/apps/alerts/admin.py \
  backend/apps/alerts/management/commands/configure_measurement_monitor.py \
  backend/apps/alerts/migrations/0004_measurementmonitor.py \
  backend/apps/alerts/models.py \
  backend/apps/alerts/services/interactive.py \
  backend/apps/alerts/services/measurement_monitor.py \
  backend/apps/alerts/tasks.py \
  backend/apps/business/admin.py \
  backend/apps/business/management/commands/configure_emission_inventory.py \
  backend/apps/business/migrations/0005_emissioninventoryrevision_emissioninventoryresult_and_more.py \
  backend/apps/business/models.py \
  backend/apps/business/services/emissions.py \
  backend/apps/business/services/utility_rollups.py \
  backend/apps/business/tasks.py \
  backend/apps/maintenance/__init__.py \
  backend/apps/maintenance/admin.py \
  backend/apps/maintenance/management/__init__.py \
  backend/apps/maintenance/management/commands/__init__.py \
  backend/apps/maintenance/management/commands/configure_maintenance_plan.py \
  backend/apps/maintenance/migrations/0001_initial.py \
  backend/apps/maintenance/migrations/__init__.py \
  backend/apps/maintenance/models.py \
  backend/apps/maintenance/services/__init__.py \
  backend/apps/maintenance/services/orders.py \
  backend/apps/maintenance/tasks.py \
  backend/apps/notifications/admin.py \
  backend/apps/notifications/migrations/0003_notificationdelivery_claim_expires_at_and_more.py \
  backend/apps/notifications/migrations/0004_notificationdelivery_route_and_more.py \
  backend/apps/notifications/migrations/0005_notificationroute_template.py \
  backend/apps/notifications/models.py \
  backend/apps/notifications/services/delivery.py \
  backend/apps/notifications/services/reliable_delivery.py \
  backend/apps/notifications/services/routing.py \
  backend/apps/notifications/services/smtp.py \
  backend/apps/notifications/tasks.py \
  backend/apps/reports/services/emissions.py \
  backend/apps/reports/services/operations.py \
  backend/apps/reports/services/scoped_handlers.py \
  backend/apps/reports/services/utility.py \
  backend/apps/workspace/analytics_dashboards.py \
  backend/apps/workspace/indicator_dashboards.py \
  backend/apps/workspace/services.py \
  backend/config/admin.py \
  backend/config/settings/base.py \
  backend/tests/test_emissions.py \
  backend/tests/test_maintenance_orders.py \
  backend/tests/test_notification_delivery.py \
  backend/tests/test_numeric_alerts.py \
  backend/tests/test_reliable_notifications.py \
  backend/tests/test_worker_tenant_scope.py \
  docs/common-ums/API_INVENTORY.md \
  docs/common-ums/ESG_AND_OPERATIONS_CANDIDATE.md \
  docs/common-ums/FRONTEND_INTEGRATION_CONTRACT.md \
  docs/common-ums/HANDOFF.md \
  docs/common-ums/INDICATORS_AND_OPERATIONS_CANDIDATE.md \
  docs/common-ums/LICENSING_ARCHITECTURE.md \
  docs/common-ums/PROJECT_STATE.md \
  docs/common-ums/PROTOCOL_AND_ROLLUP_CANDIDATE.md \
  docs/common-ums/REQUIREMENT_TRACEABILITY.md \
  docs/common-ums/TASK_REGISTER.md \
  docs/common-ums/TEST_STRATEGY.md \
  docs/common-ums/openapi/v1.3.0-rc.1-esg-operations.yaml
git diff --cached --check
git diff --cached --stat
git commit -m "feat(ums): add ESG inventories and scoped operations workflows"
git log -1 --oneline
git status --short
```

## Alert and scheduler follow-up

The Windows setup and ESG and operations qualification were recorded at
`043da71`. The follow-up ordinary PostgreSQL regression passed 128 cases
at 85.82% coverage, and the focused BMS TimescaleDB test passed. See the
[qualification record](TEST_STRATEGY.md#alert-lifecycle-and-scheduler-follow-up).

Continue with derived-indicator alert rules and validate every underlying
source at evaluation and delivery. The [task register](TASK_REGISTER.md)
tracks the remaining implementation and acceptance work.

## Derived-indicator alert qualification

The current worktree adds versioned derived-indicator alert evaluation.
`alerts.0006` bounds result age and `alerts.0007` stores the authorized
evaluation user, cadence and next evaluation time. Configure a rule with
`python backend/manage.py configure_derived_alert alert.json --actor PLATFORM_ADMIN_UUID --organization ORGANIZATION_UUID --publish`.
The manifest includes `code`, `name`, `derived_metric`, nullable `site`,
`evaluation_actor`, `evaluation_interval_seconds`, `severity`, `operator`,
`threshold`, `clear_operator`, `clear_threshold`, `duration_seconds`,
`clear_duration_seconds` and `max_age_seconds`. Publication checks the active
formula's current source grants for the configured evaluation user. Revoking
one of those grants denies further evaluation.

Beat claims due rules under row locks and enqueues after commit. The standard
PowerShell command remains `.\scripts\qualify_common_ums.ps1 -Stage postgres`;
the narrow diagnostic stage is
`.\scripts\qualify_common_ums.ps1 -Stage indicator-alert`.
The tested worktree passed 129 PostgreSQL cases and three subtests (two
TimescaleDB cases deselected), at 85.77% coverage, in 319.25 seconds, exit 0.
The focused alert test passed. This does not establish distributed worker
acceptance. Runtime maintenance, authenticated delivery receipts, complete
protocol-event mappings, and other open Milestone B requirements remain.

## Runtime maintenance and provider receipt qualification

The current uncommitted Gate 1 work adds `maintenance.0002_runtime_maintenance`
and `notifications.0006_provider_delivery_receipts`. Runtime maintenance uses
an explicitly configured evaluation user, a role-bound canonical time
counter, a fresh good commissioning baseline, bounded history and the shared
conservative counter-period service. The focused runtime stage passed its
synthetic due, duplicate, finish/reset, stale and reset checks.

The provider callback is channel-scoped and HMAC authenticated using an active
same-organization TOKEN credential, a five-minute signed timestamp window and
the exact bounded request body. The callback records idempotent provider
states and audit evidence. Conflicting final states become `UNKNOWN`; stale
events are retained without rolling back delivery state. A focused fake
provider receipt test passed. Vendor-specific callback and state-mapping
contracts remain external dependencies. OpenAPI `1.4.0-rc.1` was generated
and strictly validated; all earlier artifacts remain frozen.

The latest complete ordinary PostgreSQL regression for this worktree passed
131 tests and three subtests; two TimescaleDB tests were deselected; statement
coverage was 86%; execution took 463.07 seconds; exit code was 0. The focused
receipt stage passed one test. Ruff, formatting, locked dependency, Django
system and diff whitespace checks passed. This does not qualify the focused
BMS path on this exact worktree or establish distributed worker, performance,
recovery or Milestone B acceptance. This source snapshot is checkpointed on
`feature/refactoring` at `ed3db19`.

The running Compose stack reported that `scheduler_collectionschedule` is
missing. Its `schema-check` runs `migrate --check`; it does not apply
migrations. Confirm the Compose database is the intended development database
and that a backup exists, then apply the tracked migrations with
`docker compose run --rm --no-deps api python manage.py migrate` while the
database service is running. Do not run this against an operational database
without the required approval.

## Development Compose migration follow-up

The owner applied five pending migrations across alerts, maintenance and
notifications. The one-shot schema check exited 0 and the API and workers
started. The scheduler initial migration was already recorded in the database
before this operation, so the earlier missing-table traceback cannot be
attributed to these five migrations. A subsequent database query confirmed
the scheduler relation in `public` on the Compose development database.
A log sample showed 98 successful scheduler dispatches and zero missing-table
matches. The Compose service names for diagnostics are `scheduler-worker`
and `celery-beat`.

## Operations dashboard widgets

Workspace manifests can declare `operations_dashboards` alongside the existing
dashboard groups. Each operations widget specifies its registered `kind`,
layout, and one to twenty distinct source UUIDs in `sources`. Use alert UUIDs
for alert and unread widgets. Use work order UUIDs for maintenance widgets.
Publication validates organization ownership. Listing and data requests
revalidate every binding against current grants and the active context. A
widget with an inaccessible binding is hidden, and its data route returns 404.
Published metadata omits source IDs.

The registered kinds are `active_alerts`, `critical_alerts`,
`unacknowledged_alerts`, `alert_severity`, `unread_notifications`,
`open_work_orders`, `overdue_work_orders`, and `work_order_status`.
Counts reflect current state for the published sources. Unread count examines
up to the 100 newest unread inbox rows for the current recipient and bound
alerts. Counts are limited to those rows and those sources.

Ordinary PostgreSQL 17.12 qualification passed 131 tests and three subtests,
with two TimescaleDB tests deselected. Coverage was 85.59% (10,070 statements,
1,451 missed), runtime was 294.28 seconds, and the stage exited successfully.
The regression exercises publication, inbox count changes and permission
revocation through the mounted dashboard routes. The dependency lock, Ruff,
Django system check, migration autodetection and strict OpenAPI validation
passed. There are no model or migration changes in this slice.
The mounted BMS regression on TimescaleDB 2.32.1 passed in 105.00 seconds
with 52% focused statement coverage and exit code 0.

Rule-bound operational summaries, additional widget types, reusable templates,
scheduled report authorization, unified onboarding and customer acceptance
remain open. The derived alert evaluator is implemented and has focused
PostgreSQL evidence at `70f9d34`. Gate 1 formal acceptance remains open for
remaining protocol events and derived alert lifecycle integration.

## Authorized report schedules

The authenticated schedule creator becomes the execution identity. Creation
leaves the schedule inactive. Activation requires current organization-wide
report permissions and independently checks the selected report handler's
sources. Only registered handlers with source authorization are eligible.
Existing schedules without an execution identity are excluded from dispatch.
Their already queued runs cannot generate an artifact.

Schedules use five-field cron with an IANA timezone. The scheduler skips
nonexistent wall-clock times during a spring-forward transition and uses the
first occurrence of a repeated time during fall-back. On late dispatch it
queues one run for the stored due slot and computes the next slot after the
current time. Additional missed slots are skipped. Relative windows end at
the stored slot and subtract the configured number of elapsed hours.

A unique schedule and slot pair prevents duplicate runs. After a failed
broker publication or dispatcher restart, the next dispatcher tick offers
queued runs again. The worker locks the run and validates its owner,
configuration and source authorization before generation. A failed report
is recorded as a terminal outcome. The next recurrence is independent.
Deactivation blocks queued execution. Historical scheduled progress and
downloads are limited to the recorded execution owner with current report
and source grants. A scheduled run pins its report handler. A handler change
blocks execution and access to existing artifacts from that run. Execution
also rejects any change to the materialized parameters during revalidation.

A relative report uses a registered definition with datetime parameters
named `start` and `end`. Submit the definition UUID, name, cron
`expression`, IANA `zone`, `output_format`, non-time `parameters`,
and `lookback_hours` to the schedule creation route. Activate the returned
schedule with `{"active": true}`. The existing progress and download URLs
use the run and artifact UUIDs returned through the schedule history and run
progress routes.

## Dynamic operations filters and derived incidents

An operations widget can use a `filters` object in place of `sources`.
It requires `lookback_hours` from 1 to 744. It accepts applicable status,
severity, acknowledgment and due-date enums, and scoped site, location,
equipment and utility system UUIDs. Inbox widgets cover unread sent web
notifications for the current user. The query intersects the published
filters with workspace context and the device scope allowed by the current
feature and action grants. The registered handler checks individual source
provenance before counting. Dynamic alert and work order widgets aggregate
the complete matching scope in PostgreSQL. Inbox counts still require
per-delivery route and preference checks. The inbox scan is bounded to 100
unread deliveries and returns `complete: false` when that bound is reached.
In that case the count is a lower bound. Explicit bindings remain supported.

Derived incident detail, transitions and occurrence history use the existing
alert lifecycle and reauthorize the recorded indicator inputs at read time.
The derived endpoints use the alert API release switch. The existing numeric
alert routes and their schemas are preserved. Broader protocol-event mappings
and delayed-event policy remain open.

The ordinary PostgreSQL 17.12 regression passed 133 tests and three subtests,
with two TimescaleDB tests deselected. Statement coverage was 85.84%
(10,472 statements, 1,483 missed), runtime was 302.85 seconds, and the stage
exited 0. The suite covers scheduled dispatch replay, wrong tenant worker
calls, revocation before execution, artifact access after revocation and
after a handler change,
dynamic alert and work order updates, and derived incident source revocation.
The focused mounted BMS test passed on TimescaleDB 2.32.1 in 117.58 seconds
with 51% focused statement coverage and exit code 0. Strict OpenAPI
validation passed for versions 1.6.0-rc.1 and 1.7.0-rc.1 and comparison
preserved existing paths and components.

## Commissioned trap observations and equipment service history

The trusted normalized SNMPv3 receiver can supply a timezone-aware
`observed_at` alongside its stable event ID. Migration `alerts.0008` records
that time separately from backend receipt time and pins the endpoint and
commissioning revision UUIDs. The backend checks the active receiver,
credential, device scope and current published configuration before storing
an event. Conflicting reuse of a receiver event ID is rejected.

Timestamped observations use observation time for suppression and transition
ordering. The stream is the device, commissioned endpoint and enterprise OID.
A matching later or equal observation prevents a delayed event from changing
an incident. Recovery applies only to the matched rule and source stream.
Suppressed observations remain in history and count toward the ordering
boundary. Legacy input retains receipt-time behavior before the device rule
has timestamped history. It cannot mutate the rule after timestamped admission.
Wire runtime and the receiver's sender time quality require separate acceptance.

The existing report registry now supports
`operations.equipment_service_history.v1` with `asset`, `start` and `end`.
The handler revalidates equipment and work order access for the selected
period and exports up to 500 service events from at most 100 orders.

The ordinary PostgreSQL 17.12 stage passed 133 tests and three subtests,
with two TimescaleDB cases deselected, in 654.45 seconds. Statement coverage
was 85.81% (10,554 statements, 1,498 missed). The passing suite covers
duplicate delivery by concurrent workers, timestamp conflicts, old causes
and clears, unrelated enterprise recovery, suppression at observation time
and receiver credential revocation. Dashboard tests verify exact counts
above 100, bounded SQL query counts, invalid ownership exclusion and the
inbox completeness flag. Equipment service history generation and download
authorization passed with the existing CSV exporter.
The mounted BMS case passed on TimescaleDB 2.32.1 in 208.64 seconds with
51% focused statement coverage. Both qualification stages exited 0.

## Equipment analytics widgets

Publish equipment analytics widgets in a workspace manifest under
`equipment_analytics_dashboards`. The widget fields and result semantics are
in the [frontend contract](FRONTEND_INTEGRATION_CONTRACT.md#equipment-analytics-widgets-v190-rc1).
The ordinary PostgreSQL regression passed 133 tests and three subtests at
86.05% coverage. Repository-level assistant instructions are in `CLAUDE.md`.

Next executable action: implement the reusable dashboard template catalog
(DASH-01 / NAV-01) as validated builders. These compose the existing
dashboard groups and navigation nodes for the 19 approved templates. Then
continue with the remaining report handlers and unified onboarding.

## Dashboard template catalog

`python backend/manage.py configure_workspace_templates --catalog` lists the
19 versioned templates:

- `general`, `executive`, `utility_overview`
- one per utility: `electricity`, `water`, `natural_gas`, `diesel`, `steam`,
  `compressed_air`, `thermal_energy`
- `utility_systems`, `equipment_monitoring`, `industrial_monitoring`,
  `environmental_bms`
- `business_intelligence`, `esg_sustainability`
- `alerts_events`, `notifications`, `maintenance_work_orders`

A manifest renders template instances into a normal workspace revision:

```json
{
  "schema": "common_ums.workspace_templates.v1",
  "base": "published",
  "groups": [{"code": "utilities", "label": "Utilities", "icon": "utility", "order": 10}],
  "instances": [
    {
      "template": "electricity", "version": 1, "code": "electricity", "label": "Electricity",
      "navigation": {"group": "utilities", "order": 1},
      "widgets": [
        {"group": "device", "code": "main", "label": "Main incomer", "kind": "consumption",
         "device": "DEVICE_UUID", "metric": "MEASUREMENT_UUID",
         "display": {"refresh_seconds": 60, "decimals": 1}},
        {"group": "equipment", "code": "sec", "label": "Genset SFC",
         "kind": "specific_fuel_consumption", "asset": "ASSET_UUID",
         "consumption_role": "fuel", "production_role": "energy_out"},
        {"group": "operations", "code": "alarms", "label": "Alarms", "kind": "active_alerts",
         "filters": {"lookback_hours": 24, "utility_system": "SYSTEM_UUID"}}
      ]
    }
  ]
}
```

Each widget's `group` picks one of the existing dashboard groups: `device`,
`indicator`, `analytics`, `operations` or `equipment`. All other fields are
those of that group, with layout computed automatically unless `layout` is
given.

**What is checked:**
- **Licensing:** the template's navigation feature and every widget's feature
  must be licensed for the tenant.
- **Utility match:** utility templates accept only sources belonging to
  utility systems of that utility.
- **Conflicts:** `base: "published"` keeps hand-authored dashboards and
  navigation, replaces items previously generated from the same instances,
  and rejects code conflicts.

**Workflow:**
1. Preview with `--preview`.
2. Save a draft with no flag.
3. Publish explicitly with `--publish --actor ADMIN_UUID`.

Unchanged reapplication returns the existing revision. `--readiness`
reports collection readiness per widget and missing recommended widgets.
`--history` lists revisions.

## Additional report sources

The four sources listed in the API inventory reuse existing calculations and
authorization. `.\scripts\qualify_common_ums.ps1 -Stage dashboards-reports`
runs the focused template and report tests with `faulthandler_timeout=240`.
An earlier run stalled for about 20 minutes during host memory pressure. The
stall did not reproduce; two later runs finished in about 84 seconds.

## Unified onboarding (configure phase)

Use `python backend/manage.py configure_onboarding manifest.json --actor ADMIN_UUID`:
- With no flag it previews: the manifest runs completely and is rolled back.
- `--apply` applies it atomically; any failure leaves nothing.
- Add `--publish-workspace` to publish the dashboard workspace instead of
  saving a draft.
- `--export --organization ORG_UUID` returns the last applied manifest and its
  resolved references; `--history --organization ORG_UUID` lists revisions.

The platform-superuser API offers the same under `/api/v1/onboarding/`
([OpenAPI 1.12.0-rc.1](openapi/v1.12.0-rc.1-onboarding.yaml)).

**Manifest.** Schema `common_ums.onboarding.v1` has these sections, applied in
order: `tenant`, `organization`, `hierarchy` (units, sites, nested locations
of any depth), `catalog` (units, device types, manufacturers, device models,
metrics, measurements), `capabilities`, `roles`, `users`, `memberships`
(organization, unit, site or location scope), `equipment_catalog`, `devices`,
`equipment`, `indicators`, `rollups` and `workspace` (a dashboard template
manifest). A worked example is `utility_manifest()` in
`backend/tests/test_onboarding.py`.

**References.** Entities declare `ref` and later strings `"@ref"` resolve to
their UUIDs. The equipment catalog also defines `@template_<code>` and
`@utility_<code>` references.

**Guarantees:**
- Unchanged reapplication creates nothing and records no new revision.
- A differing declaration raises a conflict naming the differing fields.
- Keys that look like secrets (`password`, `token`, `secret`, `private_key`,
  `api_key`, `passphrase`) are rejected. Users are created without a usable
  password.
- Readiness reports the license state, effective features, collection
  readiness per equipment role, and workspace template readiness.
- `collection_active` is always false.

**More configure-phase sections:**
- `license`: the signed vendor response, verified against the installation's
  trusted keys. Enroll the tenant with a manifest containing only `tenant` and
  `organization`, obtain the license for that tenant UUID, then apply the full
  manifest.
- `collection`: protocol capabilities, shared collection profiles, and
  Modbus/SNMP/MQTT mappings.
- `credentials`: references to existing credential profiles only.
- `protocols`: staged and published endpoint revisions that stay inactive.
- `bacnet`: controllers and points.
- `emissions`: factors and inventories.
- `notifications`: channels, recipient groups, opt-in `preferences`,
  templates, and routes. Delayed routes with `suppress_if_acknowledged` are
  the escalation tiers.
- `report_definitions`: registered scoped sources only.

**Activation is a separate, explicit step.** Use
`python backend/manage.py activate_onboarding activation.json --actor ADMIN_UUID`.
It previews by default; `--apply` activates, and edge activation needs
`--credential-out FILE`. The admin API is `/api/v1/onboarding/activation/`
([OpenAPI 1.13.0-rc.1](openapi/v1.13.0-rc.1-onboarding-activation.yaml)).

The `common_ums.activation.v1` manifest names the `organization`. It resolves
`@refs` from the latest onboarding revision and may contain:
- `edge`: collector registration and controller publication. New collector
  credentials are returned once and never stored.
- `alerts`: `numeric`, `monitors` and `derived`.
- `maintenance`: `time` and `runtime` plans.
- `schedules`: owned by the declared `execution_user` and activated.
- `deactivate`: schedules, alert rules, maintenance plans and collector
  revocation.

**Activation guarantees:**
- Preview rolls back.
- An unchanged activation records no revision.
- The status block reports collector revision acknowledgment, last heartbeat,
  and counts of active rules, plans and schedules.

**Customer acceptance.** `backend/tests/test_customer_scenarios.py` builds
Scenario A (BMS) and Scenario B (utility) entirely from these manifests and
exercises them through the primary router.

## Next executable task: Gate 3 distributed worker qualification

Gate 2 functional requirements are qualified; record owner closure. Then
build an isolated distributed stage. Use `compose.qualification.yml`
extended with a `workers` profile:

1. **Services.** Use a loopback-only `redis:7-alpine` with tmpfs storage. Run
   Celery worker containers from the pinned runner image with the locked
   environment, joined to the qualification PostgreSQL network namespace
   (like the runner). They use a dedicated disposable database, not the
   pytest test database, and the queues `scheduler`, `operations`,
   `notifications`, `business` and `reports`. Add one `celery beat`
   container.
2. **Driver.** A Python driver in the runner migrates the database and seeds
   a synthetic tenant through the onboarding and activation manifests from
   `test_customer_scenarios.py`. It then lets Beat and the workers run:
   - numeric and derived alert evaluation
   - routing and dispatch
   - runtime maintenance
   - scheduled report generation
   - indicator and ESG calculations

   It polls the database for outcomes, with bounded timeouts.
3. **Fault injection from the PowerShell launcher:**
   - kill and restart a worker mid-task and verify claim lease recovery
     (`recover_expired_deliveries`, poll watchdog);
   - restart Beat and verify no duplicate report runs (slot uniqueness);
   - start two workers on the same queue to test concurrent duplicate
     prevention;
   - verify that late results are rejected;
   - inspect queue depth with `celery inspect` and Redis `LLEN` for
     observability.
4. **Evidence.** Record actual timings and outcomes, and keep eager or
   in-process results out of the Gate 3 evidence.

## Resume point: Gate 3 distributed stage

The distributed qualification infrastructure is committed at `7c544ab`.
Before resuming, make sure the host has at least about 3 GB of free memory.
Stop unneeded Docker stacks yourself if necessary: the qualification never
stops owner containers. Then run:

```powershell
.\scripts\qualify_distributed.ps1 6>&1 | Tee-Object -FilePath "$env:TEMP\ums-distributed.log"
```

Expect every phase through `broker_recovery` and `observability` to pass.
Evidence JSON is copied to the printed evidence directory; record it in
TEST_STRATEGY.

After that:
1. Add stale-data, derived and ESG task, telemetry replay and late-result
   phases.
2. Do the security review and migration and upgrade qualification.
3. Do the API compatibility review of the 1.14.0-rc.1 `asset`/`assets`
   discrimination.
4. Move to Gate 4 (performance, backup and recovery, deployment).

`GATE_ACCEPTANCE.md` holds the prepared Gate 2 record and the Gate 1 boundary
recommendation for owner decision.

## Resume point after `3401256` (host memory below 3 GB)

Implemented since `a6a0f4e`, with qualification pending:
- Distributed harness phases: monitors, calculations, collection late
  result through a Modbus TCP simulator, labelled observability, measured
  outage window, and the deterministic maintenance split.
- The explicit `collection` activation and deactivation section, covered in
  scenario B.
- The migration reversal and upgrade test (passed locally).
- API compatibility assertions (passed locally).
- The production Dockerfile, Compose stack and runbook (not built).

Next, with at least about 3 GB of free memory, run these sequentially:
1. `.\scripts\qualify_distributed.ps1`
2. `.\scripts\qualify_common_ums.ps1 -Stage postgres`
3. `.\scripts\qualify_common_ums.ps1 -Stage bms-timescale`
4. Build `Dockerfile.production`, then bring up `compose.production.yml` in a
   disposable project with a self-signed certificate. Verify the schema gate,
   `/health/ready/`, graceful stop and backup/restore timing.
5. Performance benchmarks.

## Resume point after the Gate 4 harnesses (host memory below 3 GB)

Status on 2026-12-01: the static gates passed on `a49f545` (`uv lock --check`,
Ruff lint, Ruff format on 335 files, and `git diff --check`). No heavyweight
stage ran. Docker Desktop had been stopped. After it was started, Docker
restarted the owner's `debonair-utility-management-system` stack (10
containers), and host free memory fell from 5.5 GB to about 1.0 GB. Those
containers belong to the owner. Stop them only with owner approval.

Added this checkpoint, not yet executed:
- `backend/benchmarks/test_reference_workload.py`, run with
  `.\scripts\qualify_common_ums.ps1 -Stage performance`. It is opt-in and
  outside the regression of record, and runs without coverage tracing.
  - It onboards 500 devices × 80 measurements through onboarding, then runs
    concurrent per-poll `TelemetryIngestionService.ingest` sweeps.
  - It measures throughput and acknowledgment percentiles, idempotent replay,
    a bounded history backfill, table growth, and latest, consumption,
    dashboard and listing read latencies.
  - Tunables are `UMS_BENCH_*`. The result is `benchmark.json` in the
    coverage directory.
  - Sample `docker stats` from the host while it runs.
- `scripts/qualify_recovery.ps1` with `compose.recovery.yml` and
  `scripts/recovery/driver.py`. It runs WAL archiving, a base backup, a
  logical dump, a primary SIGKILL, PITR to a target, a logical restore with
  the TimescaleDB pre/post-restore procedure, an artifact restore and
  post-restore writes, and records timings.
- The rollback procedures in `PRODUCTION_DEPLOYMENT.md`: application
  rollback, lossy migration reversal (approval required), and backup
  restoration.

Next, with at least about 3 GB of free memory, run these sequentially:
1. `.\scripts\qualify_distributed.ps1`
2. `.\scripts\qualify_common_ums.ps1 -Stage postgres`
3. `.\scripts\qualify_common_ums.ps1 -Stage bms-timescale`
4. `.\scripts\qualify_recovery.ps1`
5. `.\scripts\qualify_common_ums.ps1 -Stage performance`: start with
   `UMS_BENCH_DEVICES=50`, then the reference 500.
6. The production image and stack in a disposable project.

## Resume point after Gate 3 and Gate 4 qualification (2026-12-01)

Done:
- Distributed run 8 passed every phase (`c3c172c`).
- Regressions on `c3c172c`: postgres 144 passed (87%), `bms-timescale` 1,
  `timescale` 2.
- Migration upgrade acceptance (`72c9a2e`).
- Recovery run 1 (`72c9a2e`).
- Benchmarks at 50 and 500 devices.
- Product defects fixed:
  - collector poll tasks were unregistered on dedicated workers;
  - latest-value maintenance was row-by-row.

The details are in TEST_STRATEGY and GATE_ACCEPTANCE.

**Development stack.** The owner's `debonair-utility-management-system`
stack was suspended at 04:35 UTC with approval. The pre-suspension record
is `%USERPROFILE%\common-ums-dev-stack-suspension.json`. It was running
again from 06:37 UTC; this session did not restart it. Another Docker
workload (`umsverify-*` and an unnamed debonair API container) has been
active since 09:56 UTC. Neither was touched.

**Interrupted.** The full PostgreSQL regression of the ingestion
optimization was stopped by host memory pressure, and its runner was
stopped.

Next, run these sequentially with about 3 GB or more free:
1. `.\scripts\qualify_common_ums.ps1 -Stage postgres` (regression of the
   ingestion change; expect 144 or more passed and at least 85% coverage).
2. `.\scripts\qualify_production.ps1`.
3. Optionally rerun `-Stage performance` with `UMS_BENCH_DEVICES=500` for
   more sweeps on a host without contention.

Owner decisions:
- closure of Gates 1–3;
- the production WAL storage target;
- approval of performance thresholds;
- the external licensing and SMS contracts listed in GATE_ACCEPTANCE and
  PROJECT_STATE.

### Resource check on 2026-12-03

The clean source checkpoint at entry was `0567c0f`. Windows reported
1.75 GiB available physical memory, below the requested ~3 GB headroom.
The running Docker workloads were left in place. The next executable
qualification is `./scripts/qualify_common_ums.ps1 -Stage postgres` once
headroom is available, followed by `bms-timescale` and `timescale`.
Then execute the production harness and the 50-device HTTPS smoke run.
See PRODUCTION_DEPLOYMENT for the HTTPS setup, soak and restore procedures.

### Release database regression at `78354d2`

The clean source passed PostgreSQL (146 tests, 3 subtests, 87% coverage),
focused BMS on TimescaleDB (1 test), and historical TimescaleDB (2 tests).
See TEST_STRATEGY for the exact tested revision and durations.

The disposable production stack and distinct `72c9a2e` API rollback
passed. The affected distributed collection checks passed. The overall
distributed run timed out in its report burst, which then passed on a
fresh focused rerun. The authenticated one-device HTTPS smoke and
private report restart check passed. The 50-device attempt hit HTTP 429
under the existing single-source throttle. Larger HTTPS load and soak
need an approved test topology and collector rate policy. Production
WAL selection, activation and representative recovery remain open.

### Multi-controller working tree at parent `1f03b1e`

The candidate adds assignment-specific BACnet publication, checksum acknowledgment,
selective removal and atomic grouped ingestion using the existing assignment, revision
and receipt tables. Both `EDGE_API_ENABLED` and the default-off
`EDGE_MULTI_CONTROLLER_ENABLED` are required for v2 HTTP routes. See
`EDGE_INTEGRATION_CONTRACT.md` for the 500-observation aggregate limit and lifecycle.
The mounted BMS test now exercises two assignments under one credential, a bad
checksum, grouped receipt replay and selective removal. These test changes are
unqualified. The attempted mounted qualification stopped at the Windows memory
preflight with 2.35 GiB available and 79.6 GiB disk free. No operational migrations
were applied. Django system checks, in-memory migration autodetection and Ruff passed.
The earlier 147-test ordinary result and mounted TimescaleDB pass belong to the parent.
Final database, atomic rate-policy, distributed, HTTPS and recovery acceptance remain open.

The working tree now includes atomic admission for v2 ingestion, covering a shared
collector request budget, collector observation budget, tenant observation budget and
per-collector concurrency lease. The rate store rejected an injected connection
failure, and the focused live Redis test passed isolation and admission checks across
threads. Two focused tests passed against a disposable Redis 7 instance. Gunicorn,
worker-crash and lease-overrun qualification remain pending. OpenAPI 1.15.0-rc.1 passed
strict generation and structural comparison of all existing paths and components.
The latest Windows preflight measured 2.68 GiB available. The next heavyweight stage
is mounted BMS, followed by ordinary PostgreSQL and the historical TimescaleDB stage.

The mounted BMS gate has now passed for this working-tree candidate
(PostgreSQL 17.12, TimescaleDB 2.32.1, one pass in 138.98 seconds, 49% focused
coverage, exit 0). This run exercised the mounted v1 and multi-controller
v2 assertions. The vendor authority, platform frontend and independent
collector now have separate sibling repositories. Their respective README
files describe the local foundation and remaining integration work.

Ordinary PostgreSQL at `3d3deb1` passed 148 tests and three subtests in
356.28 seconds with 87% statement coverage and exit 0. Two TimescaleDB cases
were deselected. The Redis integration test was skipped in that database run.
A separate disposable Redis run passed three cases, including forced lease
expiry and verification that a delayed release leaves the successor lease
intact. That test does not measure overlapping Gunicorn requests. The
transaction-level collector lock is still the database serialization guard.

The historical TimescaleDB stage at the same application source passed two
tests in 80.54 seconds with 52% focused coverage, exit 0. The full distributed
run started with 4.8 GB free host memory and verified the isolated Redis and
PostgreSQL services. Final production and distributed acceptance remain open.

## Resume point: parallel product delivery (2026-12-07)

### Backend (`feature/refactoring`)

**Concurrency lease.** Fixed in `c0f48f8`. Before the fix, a v2 batch
request that ran past its 120 s reservation lost its slot and could overlap
a successor. Now:
- each statement is bounded to 60 s;
- the transaction commits only after an atomic Redis check that this request
  still owns its reservation with at least 10 s left; otherwise it rolls back
  with a retryable 503.

Releases were already owner-scoped: a unique member removed with `ZREM`.

**Regressions on the source of `c0f48f8`:**
- `-Stage postgres`: 151 passed, 3 skipped (the Redis-backed admission
  tests, which need `EDGE_TEST_DISPOSABLE_REDIS_URL`), 86.7% coverage.
- `-Stage bms-timescale`: 1 passed.
- The Redis-backed admission tests passed separately against a disposable
  loopback Redis.

**The multi-controller v2 candidate is still not release-qualified.**
Pending:
- distributed, production and HTTPS five-collector performance runs;
- recovery qualification on the current source;
- multi-process Gunicorn quota enforcement;
- Redis outage and recovery under load.

### Sibling applications (Desktop root)

| Application | Revision | Locally verified | Next task |
| --- | --- | --- | --- |
| `ums-license-server` | `4fc6c26` | 9 tests pass, including the cross-repository import: a vendor-issued license verified and imported by this backend, with only licensed features effective; activation API (LIC-A03) | Run the PostgreSQL concurrent-issuance test (`VENDOR_TEST_DATABASE=postgres`) |
| `ums-platform-frontend` | `72b3e3e` | 12 Vitest tests and strict typecheck; hierarchical scope and widget renderer registry (UI-03) | `next build`, browser qualification (UI-04) and a tenant-discovery contract (UI-05) |
| `ums-edge-collector` | `98fb6d2` | 19 unittest tests; read-only Modbus TCP, RTU over TCP, serial RTU (injected) and BACnet/IP on simulators (EDGE-C03) | SNMP and MQTT adapters (vetted dependencies), then a multi-assignment supervisor |

## Tenant discovery candidate (2026-12-07)

`GET /api/v1/auth/me/tenants/` (`TENANT_DISCOVERY_API_ENABLED`, default
off) lists the identity's currently selectable tenants. See the
[frontend contract](FRONTEND_INTEGRATION_CONTRACT.md#tenant-discovery-v1160-rc1-ui-05).
Next executable backend action, when at least 3 GiB is available:
`.\scripts\qualify_common_ums.ps1 -Stage postgres`, then
`qualify_distributed.ps1` and `qualify_production.ps1`. Locally, the venv
script trampolines broke after the directory move. Use
`uv run python -m pytest` instead of `uv run pytest`.

## Operations feeds and UI-04 harness (2026-12-07)

- New gated routes: `alerts/feed/` and `maintenance/work-orders/feed/`
  (`OPERATIONS_FEED_API_ENABLED`). See the
  [frontend contract](FRONTEND_INTEGRATION_CONTRACT.md#operations-feeds-v1180-rc1-ui-07).
- Report artifact storage keys are POSIX on every host. This fixed missing
  downloads on Windows hosts.
- UI-04 harness: `config.settings.ui_qualification` and
  `scripts/seed_ui_qualification.py`, run against a separate database on
  55432. Procedure: `ums-platform-frontend/e2e/README.md`. Secrets are
  generated outside the repository.
- Frontend checkpoint `d5c59dc`: UI-04 passed 21 and skipped 6 on the dev
  server. The production-mode HTTPS run is pending.
- Next backend action, when at least 3 GiB is available:
  `.\scripts\qualify_common_ums.ps1 -Stage postgres`, then
  `qualify_distributed.ps1` and `qualify_production.ps1`.

## Discovery APIs and qualification blocker (2026-12-07)

- New: `api/v1/discovery.py` (UI-08..UI-11) behind `DISCOVERY_API_ENABLED`,
  with OpenAPI `v1.19.0-rc.1-discovery.yaml`.
- The ordinary `postgres` stage passed at `f7fb1ec`: 175 passed, 87%
  coverage. `bms-timescale` passed.
- Blocker for `qualify_production.ps1` (default project name):
  - Containers `common-ums-production-qual-*` were created 2026-12-03 from
    `C:\Users\MdKhalekuzzamanImran\Desktop\common-ums\infrastructure\production`
    with image `common-ums:qual-1f03b1e`. They are idle and use about
    1.6 GB.
  - They were not created by this session and were left untouched.
  - Owner decision needed: approve removing that stack, or run
    `qualify_production.ps1 -Instance <name> -HttpsPort <p> -HttpPort <p>`
    once at least 3 GiB is free beside it.
- `qualify_distributed.ps1` also waits for memory.
- UI-08..UI-11 are integrated in the frontend (`da8dc10`, `9d746a5`).
- UI-04 was rerun with discovery on: 21 passed and 6 skipped (dev server).
  Database `ums_ui_discovery` (55432) was kept for reruns.
- `e2e/discovery.spec.ts` passed in the 2026-12-13 production-mode run
  (see below).
- UI-12 `workspace/utility-dashboards/` (v1.19.0-rc.2) is implemented and
  integrated in the frontend utilities page.
- UI-13 electrical topology is implemented and integrated in the frontend
  electrical page (v1.20.0-rc.1, `ELECTRICAL_TOPOLOGY_API_ENABLED`,
  migration `configuration/0006`, which is not applied operationally).
- Known limit: readings use `read_bms` (BACnet/IP), like latest widgets.
- UI-14 tenant administration (v1.21.0-rc.1, `TENANT_ADMIN_API_ENABLED`) is
  implemented and integrated in the frontend admin page. The proxy gained
  `PATCH` for three admin routes only.
- The ordinary `postgres` stage passed at `265badc`: 194 passed, 3
  skipped, 87% coverage. `bms-timescale` also passed.
- Next: run UI-04 and `e2e/discovery.spec.ts` with `DISCOVERY`,
  `ELECTRICAL_TOPOLOGY` and `TENANT_ADMIN` enabled on `ums_ui_discovery`
  when memory allows, then the production-mode HTTPS browser run.

## Track E harness and license queue client (2026-12-07)

- An integration gap was found. `license_exchange --sync` posts a bare
  request and expects a signed envelope, but the license server only
  serves the installation-authenticated review queue.
  - Added `license_exchange --submit` and `--poll <request_id>` (LIC-C01).
    See [LICENSING_ARCHITECTURE](LICENSING_ARCHITECTURE.md).
  - Settings: `LICENSE_VENDOR_QUEUE_ENDPOINT`,
    `LICENSE_VENDOR_CREDENTIAL_FILE` and `LICENSE_VENDOR_CA_FILE`.
- Track E (TRK-E01) passed at `49a9551` with vendor `e07ebb7` and
  collector `aa3856c`, one test in 37 seconds. Browser acceptance is
  outstanding. See [TEST_STRATEGY](TEST_STRATEGY.md) for the individual
  service, protocol and HTTPS assertions.
- For the rerun, use the documented disposable PostgreSQL environment and
  a dedicated loopback Redis on 56379 with the documented `redis:7-alpine`
  image, no persistence, and a 64 MiB limit. Verify its identity. After
  prerequisites start, require 3.40 GiB free and monitor the 3 GiB runtime
  floor. From the backend repository set `UMS_QUALIFY_TRACK_E=1` and
  `EDGE_TEST_DISPOSABLE_REDIS_URL=redis://127.0.0.1:56379/0` and run
  `uv run --locked python -m pytest backend/tests/test_track_e_integration.py`
  using the isolated database connection. Record the actual source snapshots.

## Tenant invitation candidate (2026-12-10)

- `TENANT_INVITATIONS_API_ENABLED` remains default off. The mounted API
  supports organization-scoped invitations, role choice and token activation.
  Manual delivery requires an explicitly configured HTTPS activation URL.
  Backend PostgreSQL focused result is 15 passed, including concurrency and
  migration reversal. Production delivery provider is still an owner decision.
- Read the [frontend contract](FRONTEND_INTEGRATION_CONTRACT.md#tenant-user-invitations-ui-15)
  and the frontend `e2e/README.md` for the browser workflow.

### Next executable release qualification

On a Linux host with the four repositories side by side, check out the
selected local commits, verify the documented disposable Compose project
and run the following commands sequentially from the backend repository.

```bash
bash scripts/qualify_common_ums.sh postgres
bash scripts/qualify_common_ums.sh bms-timescale
bash scripts/qualify_common_ums.sh timescale
```

The Linux runner verifies the pinned TimescaleDB image, project label,
loopback binding and database identity. Run only one heavyweight stage at a
time. Check memory after prerequisites and monitor at least 3 GiB available.
The existing distributed, production and recovery PowerShell launchers also
have Windows host dependencies. Execute those on a Docker-enabled Windows
qualification host using the documented commands. Use an unused
`-Instance` and explicit unused ports for a new production qualification
when the default project is owned by someone else. The recovery script now
refuses to tear down a project unless the current invocation started it.

For Track E on Linux, verify the existing qualification PostgreSQL project,
then create a fresh loopback Redis fixture on 56379 using the documented
Redis 7 Alpine image and a 64 MiB Redis data limit, with persistence disabled.
Use a unique container name, confirm port, image and empty database, and
record its container ID. With the qualification database URL set and
at least 3.40 GiB available after prerequisites, run:

```bash
PYTHONPATH=backend UMS_QUALIFY_TRACK_E=1 \
  EDGE_TEST_DISPOSABLE_REDIS_URL=redis://127.0.0.1:56379/0 \
  uv run --locked python -m pytest backend/tests/test_track_e_integration.py
```

Stop only that newly provisioned Redis instance after the run. The earlier
passing test does not cover the current four revisions or the production
frontend. Extend the harness with the production browser using the actual
collector stream and private report artifact workflow.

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
