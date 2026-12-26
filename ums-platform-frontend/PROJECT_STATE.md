# Platform frontend state

Checkpoint: 2026-12-13. Milestone B is not declared, and nothing here is product acceptance.

| Requirement | Status | Evidence |
| --- | --- | --- |
| UI-01 Session lifecycle | Implemented | Server-action login, renewal and logout with HttpOnly cookies. The proxy renews once on 401. UI-04 shows that browser script cannot read tokens, that sign-out clears session state, and that protected pages redirect to login |
| UI-02 Workspace and scope | Implemented | Tenant discovery (UI-05) and a hierarchical tenant → organization → site → location selector. The query cache is partitioned by identity, tenant, organization, site and location. A single tenant, organization or site is selected by default. A site-granted operator opens its site |
| UI-03 Dashboard engine and modules | Implemented (candidate) | Renderers cover all five backend dashboard groups: live monitoring, utility analytics, equipment, indicators and operations. Modules: alarms, notifications, devices, locations, utilities, electrical topology, equipment, reports, admin and settings. Navigation comes from the backend and is pruned to dashboards readable in the scope |
| UI-04 Browser qualification | **Passed locally (production build, verified-HTTPS backend)** | 2026-12-13: `next start` with 30 passed and 24 intentional desktop-only skips on desktop, tablet and mobile, against an isolated backend over verified HTTPS. See Verification. Earlier dev-server run: 21 passed and 6 skipped |
| UI-05 Tenant discovery | Implemented | Uses `GET auth/me/tenants/` (backend v1.16.0-rc.1). Manual tenant entry appears only while the endpoint returns 404 |
| UI-06 Dashboard editor | Implemented | Drag and resize, keyboard move and resize, configure, add from validated bindings, remove, save draft, publish, reset and discard. A 409 opens a conflict dialog. UI-04 covers draft, publish and a two-session conflict |
| UI-07 Organization alarm feed | Implemented | Uses `GET alerts/feed/` (backend v1.18.0-rc.1) |
| UI-08 Accessible workspaces | Implemented; passed in UI-04 (dev server) | The selector prefers `GET auth/me/workspaces/` (backend v1.19.0-rc.1, `DISCOVERY_API_ENABLED`). It needs no resource-view permission. The organization, unit, site and location lists are requested only while that route answers 404. Component regression: an operator without site-view opens its granted site, with no list requests |
| UI-09 Measurement discovery | Implemented; empty-authorization path passed in browser (positive path needs a BMS device) | Editor "Add widget" searches `GET metric-bindings/` and offers only the widget kinds the service returns. It falls back to existing validated bindings on 404 |
| UI-10 Report discovery and history | Implemented; passed in UI-04 (dev server) | Reports page: definition selector, allowed formats, declared parameters, a measurement picker, the period from the top bar, progress, the caller's own history (`reports/runs/mine/`) and private downloads. Falls back to identifier entry on 404 |
| UI-12 Utility-to-dashboard mapping | Implemented; passed in browser (2026-12-13) | The utilities page links each utility to the dashboards `GET workspace/utility-dashboards/` maps (backend v1.19.0-rc.2), and shows failures instead of guessing. Label matching runs only on 404 |
| UI-13 Electrical topology | Implemented; passed in browser (2026-12-13) | The electrical page draws the site's configured topology from `GET electrical/topology/` (v1.20.0-rc.1). Rows follow connection depth, not a per-site template. Reading and state statuses are explicit. Flow animates only below an energized node. The synthetic fixture is development-only and appears only on 404 |
| UI-14 Tenant administration | Implemented; member revocation and invitations passed in browser (2026-12-13); role editing, audit and settings not browser-run | Admin page tabs: members (search, add, edit role and end, revoke), roles (create and edit from assignable permissions), audit trail (filters, pages) and organization settings (v1.21.0-rc.1). The proxy forwards `PATCH` for three admin routes only, with the same-origin rule |
| UI-11 Global search | Implemented; passed in browser (2026-12-13) | The command palette adds scoped resource hits from `GET search/` (locations, devices, equipment, controllers), opens them in their site, and shows truncation and failures. It keeps page search only on 404 |

## Verification (this checkpoint)

### Production-mode browser run, 2026-12-13

- Snapshot: frontend `31ab85a` plus `e2e/access.spec.ts` (committed with
  this record). Backend code `4110fab`; seed script `701d7ab`.
- Frontend: `next build`, then `next start` on 127.0.0.1:13000, with
  `NODE_EXTRA_CA_CERTS` set to a disposable CA.
- Backend: served over HTTPS on 127.0.0.1:18443 with a disposable loopback
  certificate. TLS was verified against that CA, and the system trust store
  refused the CA. Fresh disposable database `ums_ui_current` on the native
  qualification PostgreSQL 17.11 (55438). Every candidate switch was on, with
  `TENANT_INVITATION_DELIVERY=manual`, so no email was sent.
- Result: **30 passed, 24 skipped** on desktop, tablet and mobile. The skips
  are intentional: specs that write to the database run once, on desktop.
- New `e2e/access.spec.ts` (all against the real backend):
  - UI-12: utilities link to the dashboards the service maps.
  - UI-13: the analyst sees the four configured Factory A nodes. The genset
    reading shows "Not authorized", which is the analyst's real BMS grant.
    The site operator gets an explicit "Access denied".
  - UI-09: the utility seed has no BMS-readable device, so the editor says
    no measurement is readable and disables Add. The positive selection
    path still needs a BACnet device in the browser seed (Track E browser).
  - Permission revocation during an active session: the administrator
    invites a user, who activates, signs in and opens utilities. The
    administrator then revokes the membership. The member's next
    navigation in the same session no longer reaches utility dashboards.
- Also covered by the existing specs in this run: discovery and scoped
  search; the editor (draft, publish, conflict); invalid login; an expired
  cookie with a refused refresh; token isolation and CSRF; live readings;
  the alert feed; operator scoping; private report download; sign-out; and
  invitation create, resend and activate.
- Not browser-run: role editing, the audit trail, organization settings, and
  report-definition selection beyond the existing report test. Track E with
  the browser is blocked (Docker, Redis).

- `tsc --noEmit` is clean and `eslint .` reports no problems.
- Discovery integration (UI-08..UI-11): `tsc`, `eslint` and `next build`
  pass, and Vitest has 83 tests in 11 files.
- UI-12..UI-14: `tsc` and `eslint` pass, and Vitest has 100 tests in 14
  files, all mocked. A browser run against the isolated backend with the
  new switches is pending.
- UI-04 rerun with discovery, 2026-12-07 (dev server; frontend `da8dc10`
  plus the uncommitted seed change, later committed): 21 passed and 6
  skipped.
  - Backend: a fresh disposable database `ums_ui_discovery` on 55432 with
    `DISCOVERY_API_ENABLED=true`. The seed no longer grants the operator
    `organizations.view_site` or `view_location`.
  - The backend log shows `auth/me/workspaces/` 200 and
    `reports/definitions/`, `reports/runs/mine/` and `reports/runs/` used
    by the report test.
  - The `sites/` and `locations/` 403s in that run came from module probes
    and name lookups. Name lookups now use discovery.
- `e2e/discovery.spec.ts` (operator tree without site-view, global search
  hit and open, no out-of-grant hits) passed in the 2026-12-13 run.
- Vitest at the UI-04 checkpoint: 73 tests in 10 files pass. They use mocked fixtures only, labelled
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

- Utility rollup reports now select authorized revisions from
  `reports/rollup-revisions/`. An older backend can still accept
  identifier entry.
- Tenant administration now uses an assignable-role catalog and the
  workspace hierarchy for invitations. The activation page exchanges the
  fragment token with the backend and sends the activated user to sign in.
  Production provider configuration remains outstanding.

## Invitation, discovery and session checkpoint (2026-12-10)

Lint, strict TypeScript, 103 unit/component tests and the production build
passed. A production `next start` test run used an isolated, certificate-verified
HTTPS backend. In the earlier rerun all three discovery tests passed. The
invitation browser scenario reached activation and sign in, then exposed a
stale administrator list. It now refreshes on tab mount and on request.
The run also exposed a logout disruption when the upstream connection
failed. Local logout now clears the cookies and redirects in that case.
Complete the current-source browser rerun before classifying UI-04 or
UI-15 as release-qualified.

## Next

- Run `e2e/discovery.spec.ts` against `ums_ui_discovery` (backend env as
  in `e2e/README.md`, plus `DISCOVERY_API_ENABLED=true`).
- Run UI-04 with `next start` against an HTTPS backend origin.
- Add permission-revocation-during-session and session-expiry browser
  cases.
- Implement the gaps above once backend contracts exist.

## Checkpoint 2026-12-13: entitlement visibility (`f6e0d85`)

- New Administration → Licensing tab, read-only. It reads backend
  `admin/entitlements/` (v1.24.0-rc.3, switch `TENANT_ENTITLEMENTS_API_ENABLED`);
  the proxy allows GET only. The admin tab strip now scrolls on narrow screens.
- Unit tests: 106 passed. `e2e/licensing.spec.ts` passed 6/6 on a production
  build against the isolated HTTPS backend.
- Full browser suite: 34 passed, 24 skipped, 2 failed. In the `ui04` analyst
  overview, no `kWh` value appears on tablet and mobile; desktop passed. The
  cause is not established. Rerun is open; the servers were stopped for low
  memory.
