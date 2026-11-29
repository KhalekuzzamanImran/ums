# Common UMS backend — working instructions

Common UMS is a multi-tenant, configuration-driven Utility Management System.
This repository is **only the Django backend** (modular monolith). The edge
collector runtime, frontend and vendor licensing authority are separate
applications; do not implement them here.

## Authoritative sources

Read before changing behavior; treat the code and recorded qualification
evidence as authoritative for status.

- `docs/common-ums/HANDOFF.md` — current checkpoint, workflows, next action.
- `docs/common-ums/PROJECT_STATE.md`, `TASK_REGISTER.md`,
  `REQUIREMENT_TRACEABILITY.md` — status per requirement ID.
- `docs/common-ums/IMPLEMENTATION_ROADMAP.md` — the master phase execution
  protocol (applies to every phase).
- `docs/common-ums/TEST_STRATEGY.md` — qualification evidence history.
- `docs/common-ums/SECURITY_MODEL.md`, `RESOURCE_OWNERSHIP.md`,
  `LICENSING_ARCHITECTURE.md`, `*_INTEGRATION_CONTRACT.md`, `API_INVENTORY.md`.
- `docs/common-ums/openapi/` — frozen contracts. Never edit a published
  artifact; add a new `vX.Y.Z-rc.N-<topic>.yaml` candidate instead.

Temporary checkpoint state belongs in those docs, not in this file.

## Architecture rules

- Every domain read is tenant → organization → site/location scoped and
  re-authorized per source: `feature_allows_device` (capability + license +
  action grant + scope), recorded observation provenance, and current grants
  at read time. Dashboard listings must use the same authorization as data
  reads; a widget is visible only when its data is readable.
- Reuse existing calculation services; do not duplicate formulas. Report
  unavailable results as `null` with an explicit completeness/status, never 0.
- New API surfaces sit behind the default-off release switches in
  `config/settings/base.py` and are mounted from `backend/api/urls.py`.
- Configuration is declarative and validated (workspace manifests,
  management commands). No executable SQL/Python/JS from configuration.
  Django admin stays platform-superuser only.
- Never embed vendor signing keys, invent licensing/SMS policy, contact real
  equipment, or send real email/SMS.

## Windows workflow (PowerShell 5.1 host, Linux containers for qualification)

```powershell
uv lock --check; uv run ruff check backend; uv run ruff format --check backend
.\scripts\qualify_common_ums.ps1 -Stage postgres        # ordinary PostgreSQL regression of record
.\scripts\qualify_common_ums.ps1 -Stage bms-timescale   # focused mounted BMS on TimescaleDB
```

Stages are listed in `scripts/qualify_common_ums_runner.py`. Do not pipe the
launcher through `Select-Object -Last` or `2>&1`: PowerShell 5.1 turns native
stderr into errors and drops buffered stdout when the launcher throws. Stream
with `| Tee-Object -FilePath $log | Out-Null` inside `try/catch`.
The qualification database is the disposable `common-ums-qualification`
project on loopback port 55432; never point tests at the development or an
operational database. Keep ordinary PostgreSQL and TimescaleDB coverage
separate; target ≥85% meaningful ordinary statement coverage.

OpenAPI: generate with the release `VERSION` overridden (no path prefix
override), `--validate --fail-on-warn`, then confirm every path, operation and
component of the previous frozen artifact is unchanged.

## Git

Work on `feature/refactoring`. Stage explicit paths only; never stage secrets,
`.env*`, coverage, caches or runtime files. No destructive git operations,
merges, or pushes without explicit owner approval. Associate qualification
evidence with the exact tested snapshot.

## Definition of done and handoff

A requirement is done only with working code, enforced scope/entitlements,
negative authorization tests, applicable database qualification, updated
contracts and traceability, and a qualified scoped commit. At each
checkpoint update PROJECT_STATE, TASK_REGISTER, REQUIREMENT_TRACEABILITY,
TEST_STRATEGY, HANDOFF and the affected contracts with exact results and the
next executable action, so work can resume without conversation history.
