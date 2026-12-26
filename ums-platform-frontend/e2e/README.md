# UI-04 browser qualification

These specs run against a **real, isolated Common UMS backend**. They never use
mocked fixtures. The component tests in `tests/` are mocked; these are not.

## Isolated backend (common-ums)

1. Create a disposable database on the qualification PostgreSQL (loopback
   55432) whose name starts with `ums_ui_` (the seed refuses any other), e.g.
   `ums_ui_discovery`. Never use a development or
   operational database.
2. Generate synthetic values outside the repository: an Ed25519 vendor key,
   the matching `LICENSE_VERIFICATION_KEYS`, a user password and a Django
   secret. Never commit them.
3. Export `DJANGO_SETTINGS_MODULE=config.settings.ui_qualification`,
   `DATABASE_URL`, `UMS_UI_VENDOR_PRIVATE_KEY`, `UMS_UI_PASSWORD` and
   `REPORT_STORAGE_ROOT`.
4. Enable the release switches: `WORKSPACE`, `UTILITY_ANALYTICS`,
   `EQUIPMENT`, `ALERT`, `MAINTENANCE`, `NOTIFICATION`, `REPORT`, `ESG`,
   `TENANT_DISCOVERY`, `WORKSPACE_EDITOR`, `OPERATIONS_FEED` and `DISCOVERY`, each as
   `*_API_ENABLED=true`.
5. Run `manage.py migrate`, then `python scripts/seed_ui_qualification.py`.
   The seed is idempotent: rerunning it tops readings and derived results up
   to the current hour. Save its JSON output; that file is `UMS_UI_SEED`.
6. Run `manage.py runserver 127.0.0.1:18000`.
7. For runs that may cross a whole hour, keep the synthetic meters reporting:
   run `python scripts/seed_ui_qualification.py --follow` in the background
   for the duration of the run. It prints the seed JSON first, then adds the
   new hourly readings just after each whole hour. Without it, period widgets
   whose window ends after the seeding hour correctly report incomplete data
   (`GAP_OR_ORDER`, null quantity). The analyst overview test checks this
   precondition explicitly.

The seed reuses the synthetic utility customer from the backend acceptance
suite (scenario B). It contains two factories, an org-wide analyst, a Factory
A operator, a platform administrator, and a calculation identity for the
evaluators. It also signs a synthetic license and writes 14 days of hourly
synthetic readings. Indicators and emissions are evaluated through the real
services, and one threshold alert is raised.

## Frontend

```
UMS_BACKEND_URL=http://127.0.0.1:18000 npx next dev -p 13000 -H 127.0.0.1
PLAYWRIGHT_BASE_URL=http://127.0.0.1:13000 UMS_UI_PASSWORD=... UMS_UI_SEED=/path/seed.json npx playwright test
```

`next start` refuses a plain-HTTP backend by design, so the production-mode
run needs a trusted HTTPS backend origin. Screenshots are written to
`e2e-artifacts/<project>/` (git-ignored). The editor and report tests write
real revisions and runs, so they execute once (desktop project only). The
editor restores the original label when it finishes.

For invitation acceptance, enable `TENANT_ADMIN_API_ENABLED` and
`TENANT_INVITATIONS_API_ENABLED` before seeding. Use
`TENANT_INVITATION_DELIVERY=manual` against the disposable backend so the
browser can exercise the full one-time link flow without an external
notification. Set `TENANT_INVITATION_ACCEPT_URL` to the isolated HTTPS
activation page. The invitation spec disables recording to keep tokens
and passwords out of its traces. For the production build, set
`NODE_EXTRA_CA_CERTS` to the isolated backend CA and run
`npm run build` followed by `npm start` with the HTTPS backend URL.

## Track E browser acceptance (four applications)

`e2e/track-e.spec.ts` is not run on its own. The Common UMS harness
`backend/tests/test_track_e_browser.py` drives it. The harness:

- builds this frontend (`next build`; set `UMS_TRACK_E_FRONTEND_BUILD=0` only to
  reuse a build of the same revision);
- licenses the synthetic tenant through the vendor's HTTPS activation queue;
- has the real edge collector deliver BACnet simulator readings over verified HTTPS;
- serves the backend over TLS and starts `next start` with `UMS_BACKEND_URL` and
  `NODE_EXTRA_CA_CERTS`;
- runs the `@live` tests, then replay, credential revocation and entitlement
  withdrawal, then the `@withdrawn` test.

Prerequisites:

- `npm ci` and `npx playwright install chromium` in this repository;
- the qualification PostgreSQL;
- the dedicated empty Redis used by the service-level Track E test.

```
UMS_QUALIFY_TRACK_E_BROWSER=1 EDGE_TEST_DISPOSABLE_REDIS_URL=redis://127.0.0.1:56379/0 \
UMS_TRACK_E_EVIDENCE=<private evidence directory> pytest tests/test_track_e_browser.py
```

Screenshots, Playwright logs and the JSON evidence go to the evidence directory.
Traces are off because the harness users have synthetic passwords.
