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
| Backend | `Desktop\ums\common-ums` (`feature/refactoring`) | protocols `f266072`, SNMP events `92af307`, continuity `0555274`, entitlement visibility `d34f240`; docs through this file |
| Frontend | `Desktop\ums\ums-platform-frontend` | entitlement panel and licensing spec `f6e0d85` |
| License server | `Desktop\ums\ums-license-server` | edge protocol catalog `21f84c1`, console harness `e50637c` |
| Edge collector | `Desktop\ums\ums-edge-collector` | protocol publication `a378911`, SNMP events `5870448` |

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
| Full browser suite on the current frontend build | UI | 2026-12-13: 34 passed, 24 skipped, 2 failed (`ui04` analyst overview, tablet and mobile). Root cause verified on the live widget route and stored rows: the seed's readings ended at 06:00 UTC and the run crossed 07:00 UTC, so the backend correctly returned a null quantity (`GAP_OR_ORDER`). Fixed by the seed's `--follow` mode (backend `f5df230`) and a backend-completeness precondition in the spec (frontend `4f39f92`) | Open: browser rerun blocked by host memory |
| Invitations: create, resend, activate, revoke, expiry, cross-tenant | Invitations v1.22.0-rc.1 | 32 focused backend tests on PostgreSQL 17.11 plus the browser run (manual delivery) | Qualified (isolated). The production notification provider is an owner decision |
| Vendor console (LIC-A05) | LIC-A05 | `qualification/console`: 9 passed, production settings over TLS | Qualified (isolated). Signing, export and review flows are not browser-run |
| Trust root, signed revocation, reinstatement, online sync, offline import | LIC-A04 | Vendor suite 26 passed, plus the cross-repository trust sync. Backend license focus | Qualified (focused). The production continuity matrix is an owner decision (`LICENSING_ARCHITECTURE.md`) |
| Legacy `--sync` deprecation | LIC (transport) | `tests/test_license_transport.py` | Qualified (focused) |
| Four-application service flow (vendor, backend, collector, BACnet simulator, Redis) | TRK-E01 | 1 passed at `49a9551`/`e07ebb7`/`aa3856c`. The trust-sync extension is committed but not rerun | Blocked: Docker and Redis unavailable. Browser extension open |
| Edge buffer capacity, overflow, crash, replay | EDGE-C07 | Accelerated run: 1,080,000 observations, crash and integrity tests | Qualified (accelerated). The real 72-hour and 8,000-point runs are open |
| SNMP, MQTT, Modbus RTU adapters | EDGE-C03, EDGE-C05, EDGE-C06 | Collector suite at `4a0dd1d`: 53 tests, 0 skipped (2026-12-14). The MQTT broker tests use a disposable `eclipse-mosquitto:2.0` with verified TLS: restart and resubscribe, bad credentials and untrusted CA rejected, duplicate, retained and invalid payloads | Qualified (local simulators and disposable broker). Physical serial was not qualified |
| Protocol entitlements `edge.modbus`, `edge.snmp`, `edge.snmp.events`, `edge.mqtt` (BACnet stays `bms.edge`) | EDGE / LIC | Backend `test_edge_protocol_entitlements.py` 11 passed: licensed, unlicensed, mixed, cross-tenant, entitlement removal, capacity. Vendor catalog registration 5 tests, 31 vendor tests passed on memory and PostgreSQL | Qualified (focused). No automatic grant to existing customers |
| Backend publication of Modbus TCP, RTU and RTU-over-TCP, SNMP polling, SNMP events and MQTT | EDGE / backend | Same backend file, plus collector `test_publication.py` (Modbus loopback simulator end to end; real SNMPv3 inform to the receiver, then the events route) | Qualified (focused, in-process). The cross-process HTTPS wire run is part of Track E (blocked) |
| License continuity (valid, grace with a 7-day default, expired, invalid, revoked, missing; no never-licensed exception since `d0941b7`) | LIC-A04 | `test_license_continuity.py` 8 passed with real signed licenses through each transition; 166 passed across 40 affected files | Qualified (focused) |
| Entitlement visibility (read-only) | LIC / UI-14 | Backend 2 tests; frontend unit tests 106 passed; real-backend `e2e/licensing.spec.ts` 6/6 on a production build (one earlier run hit a single mobile sign-in stall) | Qualified (isolated) |
| Owner-only secret files on Linux (POSIX 0600) | SEC (secret files) | 2026-12-14 at `b98e5fd`: `tests/test_secret_files.py` in the pinned qualification runner image, as uid 1000 on Linux 6.18 (WSL2): 1 passed, Windows-only case skipped | Qualified (isolated, focused). Windows DACL protection is kept |
| Ordinary backend regression (≥85% coverage) | all backend | 2026-12-10: 217 passed, 1 failed (NTFS 0600), 86.83%. The 0600 check is now owner-only Windows ACLs (`apps/common/secret_files.py`), with the BMS slice passing on Windows | Open at the current source: full run and Linux POSIX 0600 run not repeated |
| TimescaleDB, distributed, production deployment, HTTPS load, recovery | Gate 3, production | none at the current source | Blocked: Docker unavailable; owner stacks would auto-restart |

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
