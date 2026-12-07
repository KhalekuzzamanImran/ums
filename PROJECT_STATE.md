# Platform frontend state

Checkpoint: 2026-12-07. Milestone B is not declared, and nothing here is product acceptance.

| Requirement | Status | Evidence |
| --- | --- | --- |
| UI-01 Session lifecycle | Implemented | Server-action login, renewal and logout with HttpOnly cookies. The proxy renews once on 401. UI-04 shows that browser script cannot read tokens, that sign-out clears session state, and that protected pages redirect to login |
| UI-02 Workspace and scope | Implemented | Tenant discovery (UI-05) and a hierarchical tenant → organization → site → location selector. The query cache is partitioned by identity, tenant, organization, site and location. A single tenant, organization or site is selected by default. A site-granted operator opens its site |
| UI-03 Dashboard engine and modules | Implemented (candidate) | Renderers cover all five backend dashboard groups: live monitoring, utility analytics, equipment, indicators and operations. Modules: alarms, notifications, devices, locations, utilities, electrical topology, equipment, reports, admin and settings. Navigation comes from the backend and is pruned to dashboards readable in the scope |
| UI-04 Browser qualification | **Passed locally (dev server)** | 21 Playwright tests passed and 6 desktop-only tests were intentionally skipped, on desktop (1440×900), tablet (834×1112) and mobile (Pixel 7), against a real isolated backend. Not yet run with `next start` behind HTTPS |
| UI-05 Tenant discovery | Implemented | Uses `GET auth/me/tenants/` (backend v1.16.0-rc.1). Manual tenant entry appears only while the endpoint returns 404 |
| UI-06 Dashboard editor | Implemented | Drag and resize, keyboard move and resize, configure, add from validated bindings, remove, save draft, publish, reset and discard. A 409 opens a conflict dialog. UI-04 covers draft, publish and a two-session conflict |
| UI-07 Organization alarm feed | Implemented | Uses `GET alerts/feed/` (backend v1.18.0-rc.1) |

## Verification (this checkpoint)

- `tsc --noEmit` is clean and `eslint .` reports no problems.
- Vitest: 73 tests in 10 files pass. They use mocked fixtures only, labelled
  as such in `test/harness.tsx`.
- `next build` succeeds.
- Playwright UI-04: 21 passed and 6 skipped (the editor and report tests run
  once, on desktop).
  - Backend: an isolated Common UMS on the disposable qualification
    PostgreSQL, database `ums_ui_qualification`, seeded by
    `common-ums/scripts/seed_ui_qualification.py`.
  - Data: synthetic scenario B, a synthetic Ed25519 license, and synthetic
    readings written to telemetry tables. No live equipment was contacted.
  - Covered behavior:
    - invalid credentials;
    - tokens hidden from browser script;
    - cross-origin writes rejected;
    - analyst workspace discovery, backend navigation and live values;
    - the alarm feed and alarm detail;
    - operator site scoping and hidden organization dashboards;
    - authorized report generation with private CSV download;
    - dashboard draft, publish and conflict;
    - sign-out.
  - Screenshots go to `e2e-artifacts/{desktop,tablet,mobile}` (git-ignored)
    and were inspected.

## Defects found by real-backend qualification and fixed

Mocked tests had passed in every one of these cases.

- Equipment payloads send `roles: null`, which the schema rejected.
- Top-level locations omit `parent_location`, which broke the hierarchy tree.
- Indicator history `limit` is at most 20; the client sent 100.
- The indicator dashboard listing requires `start`/`end`.
- Slash-terminated proxy URLs caused a 308 redirect that dropped scope
  headers on POST. The client now sends slash-less paths.
- Workspace, theme and sidebar state was read from storage during render,
  causing hydration mismatches. It now uses `useSyncExternalStore`, and the
  theme script loads through `next/script` `beforeInteractive`.
- A forbidden unit list blocked the site default and the tree.
- 400 responses now show the backend's validation detail.
- The mobile top bar now always shows the current scope.

## API gaps (need backend contracts; not invented client-side)

- Electrical topology: there is no API. The page shows an unavailable
  state, plus a labelled synthetic preview in development only.
- Device-model metric bindings list: "Add widget" reuses bindings already
  validated in the organization's dashboards.
- Report definition discovery: definition and parameter identifiers are
  entered manually.
- Utility-to-dashboard mapping: the utilities page matches by navigation
  and dashboard labels.
- Global resource search: the command palette searches authorized
  navigation only.
- Tenant users, roles, audit and settings administration APIs: the admin
  page is descriptive.
- Role metadata: role defaults are derived from readable scope.
- Accessible-scope discovery for roles without site-view grants: an
  operator needs `organizations.view_site` to open its site.

## Next

- Run UI-04 with `next start` against an HTTPS backend origin.
- Add permission-revocation-during-session and session-expiry browser
  cases.
- Implement the gaps above once backend contracts exist.
