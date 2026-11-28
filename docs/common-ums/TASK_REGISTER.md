# Task Register

| ID | Task | Status | Evidence/dependency |
| --- | --- | --- | --- |
| ID-01 | Replace hardcoded test passwords and resolve Ruff S105 | Done | Generated test-only secret fixture; Ruff clean |
| ID-02 | Collect/run identity tests | Done | 14 identity tests pass |
| ID-03 | Run full suite and quality gates | Done | 31 tests; Ruff, format, lock, system check pass |
| ID-04 | Commit identity test checkpoint | Blocked | `.git/index` read-only |
| ID-05 | Generic sync/async manager and legacy migration path | Implemented; host-qualified in part | Manager and legacy migration reference preserved |
| ID-06 | Normalized email uniqueness and conflict guard | Host-qualified | Three PostgreSQL tests pass; historical identity upgrade and reversal still pending |
| ID-07 | Register custom email-based Django user admin | Implemented; integration check pending | Admin system check and form registration test pass |
| ID-08 | PostgreSQL identity uniqueness, migration preflight, and concurrency tests | Host-qualified | Three owner-run PostgreSQL identity cases passed |
| OPS-02 | Require provider confirmation and atomic delivery claim | Partial | Provider receipt required and claim atomic; provider retry/recovery remains |
| TEN-01 | Independent Tenant schema and Organization ownership link | Host-qualified | Prior additive schema and upgrade passed |
| TEN-02 | Inventory existing organization ownership | Implemented; operational mapping pending | Inventory, UUID preview and audited apply command |
| TEN-03 | Tenant membership and organization access integration | Host-qualified | Tenant membership and lifecycle cases passed |
| TEN-04 | Tenant scoped ownership, querysets, FK constraints, API/admin enforcement | Partial | Organization/site grants host-qualified. Extended grants and worker checks await the next batch |
| AUTH-01 | Deny unknown actions/object-level scope | Partial; qualification pending | Action grants constrain both queries and write relationships. Admin is platform-only |
| CAP-01 | Module/feature registry | Partial | Persistent catalog and tenant configuration implemented. Primary platform configuration owner-qualified |
| LIC-01 | Signed client license/entitlements | Partial | Verified import and rollback protection implemented. Offline and HTTPS exchange implemented, with mock tests. Platform status wired, PostgreSQL pending. Revocation and continuity remain |
| NAV-01 | Dynamic navigation API | Partial | Primary navigation and workspace reads wired behind a switch. Owner-qualified on ordinary PostgreSQL |
| EDGE-01 | Edge identity/config/health/batch APIs | Partial | Prior candidates owner-qualified. Primary machine routes wired. Primary PostgreSQL and buffered replay passed. Hypertable and operational gates remain |
| TEL-01 | Accurate idempotency and atomic latest values | Partial | Prior PostgreSQL tests pass. Locked scope validation and supersession replay await PostgreSQL |
| DASH-01 | Configurable dashboards/widget registry | Partial | Primary dashboard/widget reads wired behind a switch. Environmental and utility templates available. Utility widget PostgreSQL acceptance and broader widget types remain |
| OPS-01 | Confirmed notification delivery | Partial | False success removed; provider integrations and retry/recovery remain |
| QUAL-01 | Isolated PG/Timescale/security/load qualification | Partial | Owner passed 85 tests and three subtests. Composite-key migration and two actual-hypertable cases await host execution |
| QUAL-02 | PostgreSQL warning cleanup | Host-qualified | Latest run passed with warnings promoted to errors |
| UTIL-01 | Cumulative interval calculator | Partial | Scoped, bounded counter read and explicit quality and rollover handling. Counter calculation cases passed in the owner batch. Gated cumulative, incremental, production, observed peak and interval-demand APIs and utility period widgets implemented. PostgreSQL acceptance pending |
