# Consolidated functional acceptance matrix (2026-12-13)

This matrix records evidence only. It is **not** gate closure, Milestone B, or
product acceptance. Those remain owner decisions (`GATE_ACCEPTANCE.md`).

Status terms:

- **Qualified (isolated):** passed against real services on disposable
  infrastructure.
- **Qualified (focused):** passed a focused PostgreSQL test selection.
- **Mocked only:** component tests with fixtures.
- **Open:** not yet run.
- **Blocked:** a resource or an owner decision prevents the run.

## Snapshots

| Application | Path | Revision |
| --- | --- | --- |
| Backend | `Desktop\ums\common-ums` (`feature/refactoring`) | qualified source `473ade0` (protocols `f266072`, SNMP events `92af307`, continuity `0555274`, entitlement visibility `d34f240`, never-licensed fix `d0941b7`) |
| Frontend | `Desktop\ums\ums-platform-frontend` | `4f39f92` (entitlement panel `f6e0d85`) |
| License server | `Desktop\ums\ums-license-server` | `55283ef` (console trust action `ea6b51c`, browser licensing spec `4169aff`) |
| Edge collector | `Desktop\ums\ums-edge-collector` | `214f699` (protocol publication `a378911`, SNMP events `5870448`) |

## Functional areas

| Area | Requirement IDs | Evidence | Status |
| --- | --- | --- | --- |
| Sign-in, renewal, expiry, failed refresh, sign-out, token isolation, CSRF | UI-01 | Production `next start` with a verified-HTTPS backend, 2026-12-13 | Qualified (isolated) |
| Workspace discovery and scoping, restricted operator | UI-02, UI-08 | Same run (discovery spec) | Qualified (isolated) |
| Scoped global search, with no out-of-grant hits | UI-11 | Same run | Qualified (isolated) |
| Dashboard editor: draft, publish, conflict | UI-06 | Same run | Qualified (isolated) |
| Measurement selection | UI-09 | Same run, empty-authorization path only (no BMS device in the seed) | Partly qualified. The positive path needs a BACnet device in the browser seed |
| Reports: definitions, private download | UI-10, report revisions v1.23.0-rc.1 | Same run (existing report test). Backend revision discovery is focused | Qualified (isolated). Revision selection was not browser-run |
| Utility-to-dashboard mapping | UI-12 | Same run | Qualified (isolated) |
| Electrical topology, with analyst allowed and operator denied | UI-13 | Same run | Qualified (isolated) |
| Tenant administration: membership revocation mid-session | UI-14 | Same run | Qualified (isolated). Role editing, audit and settings were not browser-run |
| Full browser suite on the current frontend build | UI | 2026-12-14 at frontend `4f39f92`, backend `473ade0`: 36 passed, 24 skipped (documented desktop-only skips). The seed ran with `--follow`, so synthetic meters kept reporting across the hour boundary that caused the 2026-12-13 `ui04` failures | Qualified (isolated) |
| Invitations: create, resend, activate, revoke, expiry, cross-tenant | Invitations v1.22.0-rc.1 | 32 focused backend tests on PostgreSQL 17.11 plus the browser run (manual delivery) | Qualified (isolated). The production notification provider is an owner decision |
| Vendor console (LIC-A05) | LIC-A05 | License server `4169aff`/`55283ef`: 15 browser tests passed (production settings over TLS, PostgreSQL 17): customer and installation selection, protocol-entitlement plan, signing, verified export, renewal, revocation and reinstatement (`ea6b51c`), online approval and rejection, signing permissions, unauthorized refusal with a valid CSRF token, audit history. Vendor suite 32 OK on PostgreSQL | Qualified (isolated). The deployment TLS proxy run remains |
| Trust root, signed revocation, reinstatement, online sync, offline import | LIC-A04 | Vendor suite 26 passed, plus the cross-repository trust sync. Backend license focus | Qualified (focused). The production continuity matrix is an owner decision (`LICENSING_ARCHITECTURE.md`) |
| Legacy `--sync` deprecation | LIC (transport) | `tests/test_license_transport.py` | Qualified (focused) |
| Four-application service flow (vendor, backend, collector, BACnet simulator, Redis) | TRK-E01 | 2026-12-14: 1 passed in 48 s at backend `473ade0`, vendor `55283ef`, collector `214f699`, on the disposable TimescaleDB project (55432) and a fresh `redis:7-alpine` (64 MiB, no persistence) | Qualified (service level). The per-protocol cross-process run and the browser-level scenario remain |
| Edge buffer capacity, overflow, crash, replay | EDGE-C07 | Accelerated run: 1,080,000 observations, crash and integrity tests | Qualified (accelerated). The real 72-hour and 8,000-point runs are open |
| SNMP, MQTT, Modbus RTU adapters | EDGE-C03, EDGE-C05, EDGE-C06 | Collector suite at `9fda14d`: 61 tests OK (2026-12-14), including the refusal isolation fix; earlier 53 tests at `4a0dd1d`. The MQTT broker tests use a disposable `eclipse-mosquitto:2.0` with verified TLS: restart and resubscribe, bad credentials and untrusted CA rejected, duplicate, retained and invalid payloads | Qualified (local simulators and disposable broker). Physical serial was not qualified |
| Protocol entitlements `edge.modbus`, `edge.snmp`, `edge.snmp.events`, `edge.mqtt` (BACnet stays `bms.edge`) | EDGE / LIC | Backend `test_edge_protocol_entitlements.py` 11 passed: licensed, unlicensed, mixed, cross-tenant, entitlement removal, capacity. Vendor catalog registration 5 tests, 31 vendor tests passed on memory and PostgreSQL | Qualified (focused). No automatic grant to existing customers |
| Backend publication of Modbus TCP, RTU and RTU-over-TCP, SNMP polling, SNMP events and MQTT | EDGE / backend | Same backend file, plus collector `test_publication.py` (Modbus loopback simulator end to end; real SNMPv3 inform to the receiver, then the events route) | Qualified, including cross-process: 2026-12-14 `backend/tests/test_track_e_protocols.py` at backend `a77a55a`, collector `9fda14d`: 1 passed (180 s). Backend-published Modbus TCP, RTU over TCP (gateway), SNMPv3 poll, SNMPv3 inform and MQTT (disposable TLS mosquitto) read by the collector in its own process over HTTPS with Redis admission; MQTT refused without `edge.mqtt`; foreign tenant refused; unsupported options refused; inform idempotent; entitlement removal stops only that protocol; revocation keeps pending batches. Loopback stand-ins only, no physical serial |
| License continuity (valid, grace with a 7-day default, expired, invalid, revoked, missing; no never-licensed exception since `d0941b7`) | LIC-A04 | `test_license_continuity.py` 8 passed with real signed licenses through each transition; 166 passed across 40 affected files | Qualified (focused) |
| Entitlement visibility (read-only) | LIC / UI-14 | Backend 2 tests; frontend unit tests 106 passed; real-backend `e2e/licensing.spec.ts` 6/6 on a production build (one earlier run hit a single mobile sign-in stall) | Qualified (isolated) |
| Owner-only secret files on Linux (POSIX 0600) | SEC (secret files) | 2026-12-14 at `b98e5fd` (focused) and again inside the full postgres stage at `473ade0`: `test_secret_file_is_owner_only_and_exclusive` passed as uid 1000 in the pinned runner image; the Windows DACL case is skipped on Linux | Qualified |
| Ordinary backend regression (≥85% coverage) | all backend | 2026-12-14 at `473ade0`, `qualify_common_ums.ps1 -Stage postgres` (TimescaleDB 2.32.1-pg17 tmpfs, pinned uv runner): 240 passed, 5 skipped (Track E opt-in, three Redis admission, Windows DACL), 2 deselected, 88% statement coverage | Qualified |
| Mounted BMS and historical TimescaleDB | Gate 3 | 2026-12-14 at `473ade0`: `bms-timescale` 1 passed (65 s); `timescale` 2 passed, 245 deselected (82 s) | Qualified |
| Distributed workers (QUAL-03) | Gate 3 | 2026-12-14 at `5767cee`: `qualify_distributed.ps1` passed all 21 phases uninterrupted, teardown 0, minimum free 4.01 GiB. It covered worker crash during a held report lock (recovered in 2.0 s, one run, one artifact), report scope revocation, ten concurrent alert evaluations with delivery and escalation, beat-created maintenance with six concurrent dispatches yielding one work order, a missing-data window (no incident inside 60 s, triggered and then resolved), four concurrent indicator and emission tasks each producing one result (revoked task refused), stale late collection refused, one run per schedule slot, and a Redis broker outage (publish failed with a durable run; three workers reconnected in 5.5 s). Throughput bursts had no failures. Evidence: `Desktop/ums/qualification-evidence/2026-12-14-distributed-5767cee`. | Qualified at `5767cee` |
| Production deployment and distinct-release rollback | Gate 3, production | 2026-12-14 at `7aea653` (the working tree differs only by the known empty-diff `config/settings/test.py`): `qualify_production.ps1 -RollbackImage common-ums:release-d34f240` passed in 307 s, teardown 0. Non-root image (`ums`, uid 10001) with Gunicorn as PID 1. The schema gate refused both an empty schema and a reversed migration; 487-line reviewed migration plan. TLS 1.3 200, TLS 1.1 refused, HSTS, HTTP→HTTPS 301; ready with database and cache. Login, onboarding apply and reapply, and scoped reads through the proxy, with an unauthenticated request getting 401. 4 workers responding (Modbus and SNMP collector queues), Beat dispatching (37 scheduler tasks succeeded). Internal data network; only the proxy is published, on loopback; limits applied; JSON logs. Reports volume 10001:755 and not served (404); secrets absent from the image; backup dump taken; tenants 1/1 across a database restart; graceful API and worker stop and restart. Distinct-release rollback: the candidate switched to `d34f240` (image `5bc7a32…`) and back, ready 200 each way, on the current schema. Evidence: `Desktop/ums/qualification-evidence/2026-12-14-production-7aea653`. | Qualified at `7aea653` |
| Cross-Gunicorn edge admission (rate, observation and tenant quotas, concurrency, lease expiry, late release, commit boundary, worker kill, Redis outage, duplicate and unauthorized batches) | EDGE, production | 2026-12-17: `qualify_production.ps1 -MultiController -BenchmarkDevices 50 -Admission` at `cd845e6` + harness `ecb5ee8` passed in 692 s. Request rate 12/18; observation and tenant quotas 429 beyond the limit; concurrency 429; expired leases 503; replacement and replay 200 with one receipt; conflicting reuse 409; killed worker 502, then the orphan lease expired in 117.8 s; Redis outage 503, then recovered 200; wrong token and other collector 403; foreign assignment 409. Worker PIDs 8, 9, 10, 229. Evidence `2026-12-17-admission-ecb5ee8` | Qualified |
| Browser-level four-application Track E | Milestone B | 2026-12-17: backend `7ae8d02`, frontend `cffe9af`, vendor `55283ef`, collector `9fda14d`, production build; 2604 s. License through the vendor HTTPS queue, Modbus refused, BACnet configuration acknowledged, real collector delivery (20.5, 21.5). 6/6 `@live`: licensing, dashboard, alert acknowledgment, private report download, visitor and foreign-tenant refusal. Replay: one receipt. Revocation: pending retained. 1/1 `@withdrawn`. Selective removal of a licensed protocol is proven at TRK-E02 (cross-process), not in the browser. Evidence `2026-12-17-track-e-browser-7ae8d02` | Qualified |
| Recovery and PITR (current source) | Gate 4 | 2026-12-17 `qualify_recovery.ps1` at `cd845e6`, 164.5 s: PITR and logical restores matched on 121 tables; 22/22 record classes; post-target rows excluded (168); PITR RTO 14.31 s; logical restore 7.76 s; WAL archived 1.0 s after switch; artifacts 5/5; post-restore writes succeeded. Isolated scale (91 MB), not production-size DR. Evidence `2026-12-17-recovery-cd845e6` | Qualified (isolated scale) |
| Production rollback with the rebuilt `d34f240` image | Gate 3, production | 2026-12-17 at `ecb5ee8`, 405 s: rollback `sha256:423aba9266466bba7d93d6c3edb30cc70dabde4164dfc094c9e458c086a60f5a` ready 200, candidate `sha256:f6e1a87acffb592213c185dafdbcef15695e595aa76b8a320416fd15a6a9a3f4` ready 200, plus all deployment checks. Evidence `2026-12-17-production-rollback-ecb5ee8` | Qualified |
| HTTPS load (PERF-01) | Gate 3, production | 2026-12-17 preflights: 4.71 and 5.98 GiB free against 7–8 GiB; not started. A 50-device harness smoke run was stopped by the launcher guard before load (evidence `2026-12-17-perf01-preflight`). The 2026-12-14 attempt at `7aea653` did not reach its first sweep. The service-mode 1,673 obs/s does not count. Launcher corrected in `204e663` (production 4 × 2 and limits, 4 × 5 comparison, Linux paths, sampler). Linux procedure not executed | Blocked (harness complete at `3fcfd4b`; Linux execution pending) |
| PERF-01 continuous sustained (30 min), 2× overload (5 min) and recovery (≥ 10 min) | Gate 3, production | `qualify_production.ps1 -MultiController -BenchmarkDevices 500 -BenchmarkSweeps 60 -BenchmarkProfile Overload`. 4,000,000 unique offered observations. Criteria approved 2026-12-20: existing normal-phase thresholds; quota-attributed backpressure; zero unexpected errors; full drain; exact reconciliation; no duplicates; wrong-token refusal. Infrastructure failures and missing evidence fail. Unit-tested only | Not qualified: not executed |

## Resource blocker (2026-12-14)

Docker Desktop was started under owner authorization. The idle
`common-ums-production-qual` stack (9 containers, image `qual-1f03b1e`) came
back through its `unless-stopped` policy and was stopped again with
`docker stop`; its volumes are kept. The unrelated `debonair-backend-bootstrap`
stack (5 containers) and `debonair-utility-management-system-web` keep running
untouched. With Docker idle, host free memory is 2.6–2.9 GiB of 15.4 GiB; the
WSL VM holds about 2.3 GiB and has no `.wslconfig` cap. That is below the 3 GiB
floor before any stage adds memory. Docker qualification stages, the browser
suites and Track E are therefore not started.

Second attempt, also 2026-12-14, under owner authorization: the Debonair
containers were checked as idle (health checks only, no host connections)
and stopped. Their states and restart policies are recorded in
`.qualification-postgres/debonair-restore-2026-12-14.json`, and they were
restored afterwards. Photos and Settings were closed gracefully. Chrome, Edge
and VS Code were left open because they hold active work. Host free memory
then reached at most 3.5 GiB and drifted down to 2.8 GiB at idle. The POSIX
0600 check and the MQTT broker tests ran. Every heavier stage (about 1–2 GiB
or more) stays blocked by the 3 GiB floor.

## Owner decisions outstanding

- Invitation notification provider.
- Production commercial grace value (the engineering default is 7 days, approved
  2026-12-13; see `LICENSING_ARCHITECTURE.md`).
- Commercial plans and customer license changes for the new protocol features.
- Production signing infrastructure and trust-root deployment.
- WAL archive storage and activation.
- Operational tenant mappings, and any future RLS adoption.
- Deployment-specific buffer sizing.
- Live equipment communication.
- Customer cutover.
- Gate closure or deferrals.
- Docker or Linux qualification host availability.
