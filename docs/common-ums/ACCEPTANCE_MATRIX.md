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
| Backend | `Desktop\ums\common-ums` (`feature/refactoring`) | code `4110fab`, UI seed `701d7ab`, docs through this file |
| Frontend | `Desktop\ums\ums-platform-frontend` | application `31ab85a`, specs `11422b1` |
| License server | `Desktop\ums\ums-license-server` | application `1071546`, console harness `e50637c` |
| Edge collector | `Desktop\ums\ums-edge-collector` | `8eaf698` (documentation `1af1b9f`) |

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
| Invitations: create, resend, activate, revoke, expiry, cross-tenant | Invitations v1.22.0-rc.1 | 32 focused backend tests on PostgreSQL 17.11 plus the browser run (manual delivery) | Qualified (isolated). The production notification provider is an owner decision |
| Vendor console (LIC-A05) | LIC-A05 | `qualification/console`: 9 passed, production settings over TLS | Qualified (isolated). Signing, export and review flows are not browser-run |
| Trust root, signed revocation, reinstatement, online sync, offline import | LIC-A04 | Vendor suite 26 passed, plus the cross-repository trust sync. Backend license focus | Qualified (focused). The production continuity matrix is an owner decision (`LICENSING_ARCHITECTURE.md`) |
| Legacy `--sync` deprecation | LIC (transport) | `tests/test_license_transport.py` | Qualified (focused) |
| Four-application service flow (vendor, backend, collector, BACnet simulator, Redis) | TRK-E01 | 1 passed at `49a9551`/`e07ebb7`/`aa3856c`. The trust-sync extension is committed but not rerun | Blocked: Docker and Redis unavailable. Browser extension open |
| Edge buffer capacity, overflow, crash, replay | EDGE-C07 | Accelerated run: 1,080,000 observations, crash and integrity tests | Qualified (accelerated). The real 72-hour and 8,000-point runs are open |
| SNMP, MQTT, Modbus RTU adapters | EDGE-C03, EDGE-C05, EDGE-C06 | Collector suite on loopback simulators; MQTT broker tests skipped without Docker | Qualified (local simulators). Physical serial was not qualified |
| Backend publication of SNMP, MQTT and RTU | EDGE / backend | none | Blocked: license feature code for non-BACnet edge (owner) |
| Ordinary backend regression (≥85% coverage) | all backend | 2026-12-10: 217 passed, 1 failed (NTFS 0600), 86.83% | Qualified (native, with a known platform failure). Linux rerun open |
| TimescaleDB, distributed, production deployment, HTTPS load, recovery | Gate 3, production | none at the current source | Blocked: Docker unavailable; owner stacks would auto-restart |

## Owner decisions outstanding

- Invitation notification provider.
- Production licensing continuity matrix, per operation: collection, buffered
  replay, historical data, dashboards, alerts, notifications, reports,
  configuration, device and collector allocation.
- License feature code(s) for non-BACnet edge collection.
- Production signing infrastructure and trust-root deployment.
- WAL archive storage and activation.
- Operational tenant mappings, and any future RLS adoption.
- Deployment-specific buffer sizing.
- Live equipment communication.
- Customer cutover.
- Gate closure or deferrals.
- Docker or Linux qualification host availability.
