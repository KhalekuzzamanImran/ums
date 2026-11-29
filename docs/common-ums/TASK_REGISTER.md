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
| OPS-02 | Require provider confirmation and atomic delivery claim | Partial | Provider receipt required and claim atomic; the candidate adds bounded retry and lease recovery |
| TEN-01 | Independent Tenant schema and Organization ownership link | Host-qualified | Prior additive schema and upgrade passed |
| TEN-02 | Inventory existing organization ownership | Implemented; operational mapping pending | Inventory, UUID preview and audited apply command |
| TEN-03 | Tenant membership and organization access integration | Host-qualified | Tenant membership and lifecycle cases passed |
| TEN-04 | Tenant scoped ownership, querysets, FK constraints, API/admin enforcement | Partial | Organization/site grants host-qualified. Extended grants and worker checks await the next batch |
| AUTH-01 | Deny unknown actions/object-level scope | Partial; qualification pending | Action grants constrain both queries and write relationships. Admin is platform-only |
| CAP-01 | Module/feature registry | Partial | Persistent catalog and tenant configuration implemented. Primary platform configuration owner-qualified |
| LIC-01 | Signed client license/entitlements | Partial | Verified import and rollback protection implemented. Offline and HTTPS exchange implemented, with mock tests. Platform status and its authorization qualified on PostgreSQL. Revocation and continuity remain |
| NAV-01 | Dynamic navigation API | Partial | Primary navigation and workspace reads wired behind a switch. Owner-qualified on ordinary PostgreSQL |
| EDGE-01 | Edge identity/config/health/batch APIs | Partial | Prior candidates owner-qualified. Primary machine routes wired. Primary PostgreSQL and buffered replay passed. Actual hypertables passed at `57803cf`. Expanded onboarding passed on hypertables. Milestone A closed at `4642582`. Operational gates remain |
| TEL-01 | Accurate idempotency and atomic latest values | Partial | Migration, persisted counts, latest rows and offline replay qualified at `57803cf` |
| DASH-01 | Configurable dashboards/widget registry | Partial | Primary dashboard/widget reads wired behind a switch. Environmental and utility templates available. BMS widget acceptance passed on TimescaleDB and the utility period widgets passed ordinary PostgreSQL. Broader dashboard handlers remain |
| OPS-01 | Confirmed notification delivery | Partial | Candidate SMTP configuration, retry and recovery passed PostgreSQL tests with controlled providers. End-to-end receipts and distributed execution remain |
| QUAL-01 | Isolated PG/Timescale/security/load qualification | Partial | Latest ordinary run passed 128 cases and three subtests at 85.82%. Focused BMS passed on TimescaleDB. Distributed workers, load and recovery remain open |
| QUAL-02 | PostgreSQL warning cleanup | Host-qualified | Latest run passed with warnings promoted to errors |
| UTIL-01 | Cumulative interval calculator | Partial | Scoped, bounded counter read and explicit quality and rollover handling. Counter calculation cases passed in the owner batch. Gated cumulative, incremental, production, observed peak and interval-demand APIs and utility period widgets qualified on PostgreSQL |
| EQUIP-01 | Equipment manifests and scoped inventory | Implemented | configuration.0003 and default-off detail API passed host PostgreSQL. Roles, trends and equipment analytics qualified at `4642582` |
| COMM-02 | RTU and event commissioning | Host-qualified at `05f9e55` | Serial RTU, RTU over TCP, SNMPv3 trap and advanced MQTT configuration. Trusted callback processing present. Field runtime and broker connectivity qualification remain |
| UTIL-02 | Published metering plans and distribution | Host-qualified at `05f9e55` | Owner passed scoped period, trend and authorization cases. |
| ESG-01 | Published and reproducible period inventories | PostgreSQL-qualified | Versioned factor snapshots, period results and ESG dashboard/report sources in `1f25cf8` |
| OPS-03 | Evaluate measurement and protocol-event alerts | Partial | Derived-indicator rules now have scoped stored evaluation identities, locked Beat dispatch, source-grant revalidation, freshness/quality gates, duration, hysteresis and recovery; 129-case PostgreSQL suite passes at 85.77%. Additional protocol-event mappings, broader escalation and distributed worker acceptance remain |
| OPS-04 | Scoped routing, inbox and escalation | Partial | Candidate preferences, group and role routes, delay, receipt and retry handling. Vendor SMS and final delivery evidence remain |
| MAINT-01 | Maintenance plans and work orders | Partial | Candidate time-based and corrective orders, checklist, scoped assignment and maintenance windows. Runtime triggers and calendar remain |
| SCHED-01 | Preserve poll watchdog outcomes | PostgreSQL-qualified with fake adapters | Recovery updates the run and attempt. Late results fail the current-attempt check before ingestion. Distributed worker restart evidence remains |
| OPS-05 | Derived-indicator alert evaluation | PostgreSQL-qualified | `alerts.0006`–`0007`, audited configuration command, periodic claim/dispatch and negative source-revocation test; no tenant-facing configuration API or distributed worker acceptance yet |
