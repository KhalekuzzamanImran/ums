# Milestone B acceptance report — DRAFT for owner review

Status: **draft, incomplete**. Milestone B is **not** closed and is not
proposed for closure. The mandatory production stages below have not run, so
this report cannot yet support formal acceptance. It will be completed in
place when they have run.

Prepared 2026-12-17. Evidence detail is in ACCEPTANCE_MATRIX.md,
TEST_STRATEGY.md, GATE_ACCEPTANCE.md and
`Desktop/ums/qualification-evidence/`.

Classification: **Implemented** (code present), **Tested** (automated tests
pass), **Qualified** (passed on real services on disposable infrastructure),
**Blocked**, **Awaiting owner decision**, **Awaiting formal acceptance**.

## Executive summary

All four applications are implemented for the Milestone B scope.

Qualified so far:
- the ordinary backend regression (240 passed, 88% statement coverage);
- TimescaleDB;
- licensing (vendor console browser, signed trust and revocation);
- the industrial protocols across process boundaries;
- distributed workers;
- production deployment with a distinct-release rollback;
- the production frontend browser suite.

Still open, all mandatory:
- cross-Gunicorn edge admission (harness implemented, never executed);
- the PERF-01 500-device HTTPS workload;
- current-source backup, restore and PITR;
- the browser-level four-application Track E scenario.

All are blocked by workstation memory. The development workstation (15.4 GiB)
provides 3.3–3.6 GiB free with the owner's other development tools open. The
stages need 7–8 GiB free while keeping a 3 GiB runtime floor.

## Application revisions

| Application | Branch | Revision |
| --- | --- | --- |
| common-ums (backend) | `feature/refactoring` | `7d63ad5`; application code unchanged since `7aea653`. Later commits are test tooling only: admission harness `67fa3a1`, recovery coverage `c0e2738`, browser Track E harness `7d63ad5` |
| ums-platform-frontend | `main` | `8b7ce50` (adds `e2e/track-e.spec.ts`; application code unchanged since `4f39f92`) |
| ums-license-server | `main` | `55283ef` |
| ums-edge-collector | `main` | `9fda14d` |

The owner's uncommitted `backend/config/settings/test.py` modification is
preserved; its diff is empty.

## Functional implementation status

| Area | Status | Evidence |
| --- | --- | --- |
| Tenancy, organizations, hierarchical authorization | Qualified | Ordinary regression at `473ade0`; browser discovery and scoping |
| Identity, sign-in, renewal, CSRF, invitations | Qualified | Browser suite (36 passed); 32 invitation tests. Production email provider awaits an owner decision |
| Capability registry and dynamic navigation | Qualified | Regression; browser discovery |
| Dashboards, widgets, editor | Qualified | Browser editor spec. The positive measurement selection path still needs a BMS device in the browser (browser Track E) |
| Utility analytics, ESG, indicators | Qualified | Regression; distributed calculations |
| Alerts, notifications, maintenance | Qualified | Distributed at `5767cee`. External notification delivery is not enabled (owner decision) |
| Reports and private artifacts | Qualified | Distributed; production deployment (volume 10001:755, not served) |
| Electrical topology, tenant administration | Qualified (partial) | Browser. Role editing, audit and settings were not browser-run |
| Release switches | Implemented | New APIs stay default-off; not enabled automatically |

## Security qualification

| Requirement | Status | Evidence |
| --- | --- | --- |
| TLS 1.3, HSTS, HTTP redirect, TLS 1.1 refused | Qualified | Production deployment at `7aea653` |
| Non-root runtime, no secrets in image, internal data network | Qualified | Same |
| Schema gate (empty and reversed migration) | Qualified | Same |
| Tenant isolation and negative authorization | Qualified | Regression; Track E service level; cross-process protocol test |
| Owner-only secret files (POSIX 0600) | Qualified | Runner image |
| Cross-process edge admission (rate, quota, concurrency, lease, commit boundary, Redis outage) | **Blocked** | Harness `67fa3a1` implemented, never executed. In-process tests are not cross-process evidence |

## Licensing qualification

| Requirement | Status | Evidence |
| --- | --- | --- |
| Vendor console: plan, sign, export, renew, revoke, reinstate, online approval, key registration, viewer refusal, audit | Qualified | 15 browser tests at `4169aff` |
| Signed trust, revocation, reinstatement, online sync | Qualified | Vendor and backend suites; Track E service level |
| Continuity: valid, 7-day grace, expired, invalid, revoked, missing; no never-licensed exception | Qualified | Focused PostgreSQL |
| Protocol feature codes `edge.modbus`, `edge.snmp`, `edge.snmp.events`, `edge.mqtt` | Qualified | Focused tests and the cross-process run |
| Production signing keys, commercial grace changes, customer licenses | Awaiting owner decision | Outside the authorized scope |

## Industrial protocol qualification

| Requirement | Status | Evidence |
| --- | --- | --- |
| BACnet/IP, Modbus TCP, RTU over TCP, SNMPv3 poll and inform, MQTT (TLS), each crossing process boundaries over HTTPS | Qualified | `test_track_e_protocols.py` (180 s) at `a77a55a` and `9fda14d`; loopback stand-ins and a disposable broker |
| Entitlement removal isolates one protocol | Qualified | Same; collector fix `9fda14d` |
| Collector buffering, replay, crash integrity | Qualified (accelerated) | 1,080,000-observation accelerated run. A real 72-hour elapsed run has not been made |
| Physical serial devices, live equipment | Not qualified | Excluded: no live equipment contact is authorized |

## Frontend qualification

| Requirement | Status | Evidence |
| --- | --- | --- |
| Production `next start` against a verified-HTTPS backend | Qualified | 36 passed, 24 intentional skips, at frontend `4f39f92` |
| Collector-originated readings, trends, alert acknowledgment and report in one browser run | **Blocked** | Browser Track E not started |
| Final visual redesign | Deferred | Owner decision: after functional acceptance |

## Distributed processing qualification

**Qualified** at `5767cee`: `qualify_distributed.ps1`, 21 of 21 phases
uninterrupted. It covered:
- worker crash recovery in 2.0 s;
- report revocation;
- alert escalation;
- maintenance deduplication;
- missing-window detection;
- concurrent calculations;
- stale-run refusal;
- one run per schedule slot;
- Redis broker outage with reconnect in 5.5 s;
- throughput bursts with no failures.

## Production deployment qualification

**Qualified** at `7aea653`: `qualify_production.ps1 -RollbackImage
common-ums:release-d34f240`, 307 s. It covered:
- Gunicorn as PID 1, uid 10001;
- four workers, with Beat running 37 scheduler tasks;
- the TLS checks and the schema gates;
- backup, and a database restart that kept the tenant;
- graceful restarts;
- rollback to `d34f240` and back, ready 200 each way.

The rollback image was rebuilt on 2026-12-17 after a full Docker cleanup.
It is **not** the image that was qualified:
- qualified image ID: `5bc7a32…`;
- rebuilt image ID:
  `sha256:423aba9266466bba7d93d6c3edb30cc70dabde4164dfc094c9e458c086a60f5a`.
  Layers were reused from the build cache; the config is dated
  2026-12-14T10:41:18Z.
- Base image:
  `ghcr.io/astral-sh/uv@sha256:531f855bda2c73cd6ef67d56b733b357cea384185b3022bd09f05e002cd144ca`,
  as pinned at `d34f240`.
- Source: the same `d34f240`.

Rollback evidence applies to the earlier image until the rollback is
requalified with this one.

## Performance qualification

**Blocked.** PERF-01 is 500 devices across 5 authenticated collectors at 30 s
cadence, about 1,333 observations/s over production HTTPS. It did not reach
its first sweep on 2026-12-14: the stack took the host below the 3 GiB floor.

The earlier workstation measurement of 1,673 obs/s was made in service mode
(`-Stage performance`), not over production HTTPS. It does not satisfy
PERF-01.

## Backup and recovery qualification

**Blocked** at the current source. A 2026-12-17 attempt was stopped at the
3 GiB floor during the runner's dependency install; it produced no evidence.
The driver now compares every application table by row count and content
digest (`c0e2738`), which covers licensing and trust state, receipts and
SNMP events. This is not yet executed.

Historical evidence at `72c9a2e`: - PITR to the exact target in 20 s for 71 MB;
- logical restore with 0 mismatches;
- report artifacts identical.

That is not production-size disaster-recovery acceptance. RPO 15 min and
RTO 2 h compliance need a production-size restore-rate measurement. The
production WAL target also awaits an owner decision.

## Complete product integration

- Service-level four-application Track E: **Qualified** (48 s at `473ade0`).
- Cross-process protocols: **Qualified**.
- Browser-level Track E across all four applications: **Implemented, not
  executed (blocked on memory)**. Backend harness `7d63ad5`, frontend spec
  `8b7ce50`.
  - Configuration goes through onboarding, activation and the platform
    commands.
  - The license is issued by the vendor's HTTPS queue, with Modbus
    unlicensed.
  - Readings come only from the real collector over verified HTTPS.
  - The production build is driven by Playwright as an operator, an
    unauthorized member and a foreign-tenant member.
  - Replay, revocation and entitlement withdrawal follow the browser phase.

## Remaining limitations

- Cross-Gunicorn admission, PERF-01, current-source recovery and browser
  Track E are unqualified. All four are mandatory.
- No real 72-hour elapsed-duration collector run. No physical serial or live
  equipment.
- Migration reversal `configuration.0005` is not lossless (documented).
- Production-hardware soak and restore-rate measurements were not made.

## Production readiness assessment

**Not ready for production acceptance.** Four mandatory qualification stages
are outstanding. Deployment, cutover, operational migrations and WAL
activation each still require separate owner approval.

## Outstanding owner approvals

- A dedicated qualification host, or a workstation window with 7–8 GiB free.
- Production WAL storage target, retention and recovery procedures.
- Production notification provider (email or SMS).
- Production signing-key operations and the customer licensing continuity
  matrix.
- Tenant mapping, RLS and customer cutover decisions.
- Gate 1–4 closure and Milestone B formal acceptance.

## Recommended next actions

Run the HANDOFF "Resume sequence" on a host with 7–8 GiB free:
1. cross-Gunicorn admission;
2. PERF-01 with sustained load, replay and backpressure;
3. recovery and PITR;
4. browser-level Track E;
5. final regression;
6. complete this report.
