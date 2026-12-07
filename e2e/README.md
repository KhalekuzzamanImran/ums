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
