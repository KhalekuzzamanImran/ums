# Requirement Traceability

Status means source-verified implementation, not a claim of production
qualification.

| Requirement | Evidence | Status / gap |
| --- | --- | --- |
| Identity | Manager, admin and PostgreSQL uniqueness/preflight/concurrency tests | Three PostgreSQL cases host-qualified. Historical upgrade, reversal and full authentication qualification remain |
| Tenant hierarchy | Tenant, TenantMembership, nullable Organization ownership, explicit mapping command | Prior schema and site tests host-qualified. Migration 0004 host-qualified. Operational mapping remains pending |
| Hierarchical authorization | Tenant context and action-filtered tenant, organization, business-unit, site and nested-location grants | Extended grants and worker guards implemented. Database integrity, interactive job authorization and PostgreSQL qualification remain |
| Module/feature registry | Persistent catalog and tenant configuration with dependency and cycle checks | Platform-only tenant configuration mounted. Broader endpoints remain candidates |
| Vendor-signed license client | Ed25519 verifier, stable installation ID, and replay-guarded import | Offline enrollment and renewal export/import with local status. HTTPS activation/renewal transport is mock-tested. Platform status qualified on PostgreSQL. Revocation and continuity policy remain |
| Dynamic navigation/dashboard | Workspace revisions, entitlement-filtered navigation, and independently authorized device widgets | Primary read routes wired with default-off switches. Mounted PostgreSQL passed. Utility consumption and peak-demand widgets added behind the utility switch. Version-history and wider widget types remain |
| Utility/equipment and protocols | Catalog/devices/metrics; SNMP, Modbus TCP, MQTT | Partial; BACnet controller and offline point inventory implemented. Equipment templates, systems, assets, and staged profile assignments implemented. Inventory host acceptance passed. Multi-device equipment roles and independent access passed ordinary PostgreSQL. Broader protocol commissioning and live collection remain in progress |
| Edge contract | Collection profiles/revisions and poll runtime | Partial; BACnet edge identity, configuration, heartbeat and batch candidate APIs implemented. Prior candidate flow PostgreSQL-qualified. Mounted replay passed. Actual hypertable flow qualified at `57803cf`. Operator commands passed the BMS hypertable scenario. Operational controls remain |
| Telemetry | Numeric/state tables, latest tables, ingestion/query services | Partial; persisted counts and serialized latest updates implemented. Candidate edge ingestion and bounded read APIs implemented. Owner qualified tenant/site/location provenance. Assignment-pinned offline replay implemented. Mounted PostgreSQL passed. Composite keys, historical preservation and ingestion qualified on actual hypertables |
| Analytics/ESG | Tariffs, formulas, factors and calculations | Partial; bounded cumulative counter service uses authorized provenance. Gated cumulative, incremental, production, observed peak and interval-demand handlers require configured units and quality. Consumption and production trend handlers added. Broader analytics and ESG remain |
| Alerts/notifications | Rule lifecycle and confirmed provider acceptance | Partial. Measurement conditions and versioned derived-indicator rules have scoped source revalidation; notification routing/retries plus authenticated provider-neutral HMAC receipts are implemented and receipt replay/conflict tests pass. Broader protocol-event rules, escalation completeness, vendor callback mapping and distributed worker qualification remain |
| Maintenance | Maintenance windows and scoped work orders | Partial. Time-based and runtime plans, authorized counter baselines, conservative accumulation, idempotent work orders and finish baseline reset passed focused PostgreSQL qualification. Calendar/readiness and distributed worker qualification remain |
| Reporting | Exporters, report models, storage, tasks | Partial; no built-in data handlers verified; scheduled ownership checks and tenant-prefixed storage implemented. Interactive jobs and local downloads implemented for qualification. Device history source and local scoped downloads implemented. BMS candidate flow owner-qualified. Primary local-report workflow passed PostgreSQL. Requester status and artifact discovery qualified in the mounted BMS scenario. S3 and broader report sources remain |
| Audit/admin | Audit middleware/writer and app admins | Partial; tenant scope and onboarding workflow need review |
| Deployment | Docker, Compose, CI, runbooks | Partial; bootstrap generates and applies migrations automatically |

## Durable Milestone B development checkpoint

The owner passed 112 ordinary PostgreSQL cases and three subtests at 82%
coverage. Scope includes the new commissioning and rollup migrations.
Commit `05f9e55` contains this scope and the subsequent indicators and
operations changes. The combined ordinary run passed 118 cases and the
focused TimescaleDB BMS workflow passed. Live integration remains open.

- Protocol commissioning extends the already qualified catalog, Modbus TCP,
  SNMP polling and MQTT staging. Serial RTU, transparent TCP RTU,
  SNMPv3 event routing and pinned MQTT delivery are implemented. Live
  collector and broker integration remain open.
- Utility rollup period and trends cover declared groupings from equipment
  to organization and expose provenance and distribution shares.
  The current candidate adds dashboard bindings for these rollups.

[Implementation and contract details](PROTOCOL_AND_ROLLUP_CANDIDATE.md)

## ESG and operations candidate

| Requirement | Implementation and tests | Status and remaining gap |
| --- | --- | --- |
| ESG inventories, trends and targets | business.0005, emissions service and API, test_emissions | Candidate PostgreSQL qualification passed. Catalog administration uses platform admin. Estimated activity, waste indicators and complete customer scenario remain |
| Hierarchical and ESG dashboards | analytics dashboard registry and workspace publication, test_emissions | Candidate PostgreSQL qualification passed. Operational summaries and full reusable template coverage remain |
| General alert evaluation | Measurement monitors, numeric threshold rules, `alerts.0005` and commissioned SNMPv3 recovery | Partial. Includes cooldown, occurrence history and concurrent deduplication. Derived-indicator rules, additional protocol-event coverage and broader escalation lifecycle remain |
| Notifications and escalation | notifications.0003–0005, routing, inbox and claim recovery, test_reliable_notifications | Partial. Vendor SMS, final delivery receipt processing and actual worker qualification remain |
| Maintenance | maintenance.0001, time-based plans and scoped work orders, test_maintenance_orders | Partial. Calendar, runtime scheduling and wider maintenance acceptance remain |
| Registered reporting | Scoped utility, emissions, work-order and alert-history handlers | Partial. Broader scheduled reporting, notification delivery reports and report families remain |
| Customer onboarding | Existing domain commands plus candidate publishers and admin | Partial. Unified import, readiness checks and two complete synthetic customer scenarios remain |
| Operations qualification | Established workload and recovery objectives | Windows Docker qualification is available. Distributed workers, performance and recovery evidence remain pending |
| Legacy poll recovery | Poll run and attempt watchdog, current-attempt check before ingestion, synthetic scheduler tests | Implemented. Distributed worker restart qualification remains |

## Derived-indicator alert checkpoint

Gate 1 remains open. The evaluator and its background identity have focused
PostgreSQL evidence. The derived incident API now covers authorized detail,
acknowledgment, resolution and event history, with a mounted source-revocation
regression. Further normalized protocol-event coverage remains open.

## Scheduled reporting and operational summaries

| Requirement | Evidence | Remaining gap |
| --- | --- | --- |
| RPT-01 | Migration `reports.0003`, owner-bound schedule and run, relative windows, immutable slot and handler identity, mounted progress and private downloads | Distributed broker and worker restart acceptance and additional report handlers |
| DASH-01 | Typed operations filters, complete PostgreSQL alert and work order aggregates, bounded inbox lower bounds, and mounted source revocation regressions | Full dashboard template catalog and additional operational and analytical widgets |
| OPS-07 | Derived incident detail, transitions and history use the shared alert lifecycle and revalidate indicator inputs | Remaining protocol-event work is tracked under OPS-03 |
| OPS-03 | PostgreSQL-qualified normalized SNMPv3 backend cases cover observation and receipt times, endpoint and revision, concurrent deduplication, chronological recovery and suppression. MQTT and RTU paths continue to use measurement ingestion and monitoring | Receiver and wire runtime acceptance and any approved protocol event mappings beyond the commissioned SNMP path |
| Equipment service history | Registered asset and period report uses existing work order permissions, history and exporters | Remaining equipment performance and notification history reports |

`alerts.0006` adds bounded maximum result age and `alerts.0007` adds the
persisted scoped evaluation identity and scheduling cursor. The audited
`configure_derived_alert` command validates the evaluation identity against
the active formula's source grants. Beat claims due rules with row locks and
enqueues after commit. Each evaluation rechecks every recorded indicator
source grant, formula version and provenance, including when a result is stale
or incomplete. Results must be recent, complete, good-quality and within the
active formula version. Duration requires contiguous periods; invalid or
historical results cannot open real-time alerts. Thresholds, complementary
equality, hysteresis, cooldown, deduplication, acknowledgement, resolution,
maintenance suppression and automatic recovery reuse the existing lifecycle.

The ordinary PostgreSQL qualification at the current worktree passed 129 tests
and three subtests, with two TimescaleDB cases deselected, on PostgreSQL
17.12; TimescaleDB 2.32.1 was available. Coverage was 85.77% (9,593 measured
statements, 1,365 missed); execution was 319.25 seconds and exit code 0.
The focused `indicator-alert` stage passed its end-to-end publication,
dispatch, trigger, duplicate-evaluation and source-revocation test. The focused
BMS TimescaleDB stage was not rerun because this change does not modify its
hypertable ingestion or BMS read paths. This does not qualify distributed
Celery/Redis execution; Beat dispatch behavior was tested under PostgreSQL,
while production-like workers remain open.

No public alert-rule API was added. Configuration uses the audited platform
management command; the evaluator is an internal Celery task. A versioned
external contract is required if a tenant-facing alert administration route is
approved later.

[Candidate implementation and API details](ESG_AND_OPERATIONS_CANDIDATE.md)

## Equipment analytics dashboard bindings

| Requirement | Evidence | Remaining gap |
| --- | --- | --- |
| DASH-01 equipment widgets | `apps/workspace/equipment_analytics_dashboards.py`, `api/v1/equipment_analytics_dashboards.py`, OpenAPI `1.9.0-rc.1`, mounted test `test_equipment_intensity_and_published_widgets_enforce_secondary_scope` | Equipment trends, comparison widgets and template catalog |

Kinds `runtime`, `availability`, `energy_efficiency`, `intensity`,
`energy_intensity`, `specific_fuel_consumption`, `readiness` and `freshness`
delegate to the existing runtime, ratio, readiness and freshness services.
Publication rejects incompatible roles and units. The listing and the data
route share one authorization function. The test covers revoking one source
grant, removing a licensed feature, release switches, access from another
tenant, and null results for missing or stale data.

## Reusable dashboard template catalog

| Requirement | Evidence | Remaining gap |
| --- | --- | --- |
| DASH-01 templates | `apps/workspace/template_catalog.py` (19 templates, version 1), `configure_workspace_templates`, `api/v1/workspace_templates.py`, OpenAPI `1.10.0-rc.1`, `tests/test_workspace_templates.py` | Additional trend and comparison handlers |
| NAV-01 | Navigation groups and scopes in `apps/workspace/services.py`; mounted navigation assertions for license, permission, scope, switch and tenant | Frontend rendering is a separate deliverable |

The 19 templates all render validated drafts in preview with per-widget
readiness. Eight representative templates were published with a hand-authored
dashboard preserved. Their navigation and widget data were read by a scoped
user through the primary router. The tests cover:

- revoking one permission
- removing a licensed feature
- a release switch
- organization-only scope
- access from another tenant
- superuser-only administration

Rejected inputs are:

- an unknown template
- a wrong version
- a disallowed widget kind
- missing required widgets
- a utility mismatch
- a scope mismatch
- a duplicate instance
- an undeclared group
- a wrong manifest schema
- invalid display hints
- an unlicensed feature

## Trend and recent-event widgets

| Requirement | Evidence | Remaining gap |
| --- | --- | --- |
| DASH-01 trends | `equipment_runtime_trend` and `equipment_ratio_trend` bucket the existing runtime and ratio calculations. `alert_trend` counts `TRIGGERED` occurrences exactly over the authorized filter scope; `recent_alerts` is bounded with an exact total. Covered by `test_equipment_and_operational_trend_handlers` | Multi-asset and site comparison widgets |

## Report source catalog

| Requirement | Evidence | Remaining gap |
| --- | --- | --- |
| RPT-02 | `apps/reports/services/equipment.py`; `tests/test_equipment_reports.py` checks CSV row values, XLSX cells, PDF output, null-not-zero buckets, omission of recipient and body content, revocation before request and after generation, and release switches | Scheduled and distributed execution of the new sources is covered by the existing RPT-01 lifecycle; distributed worker acceptance remains Gate 3 |

## Unified onboarding

| Requirement | Evidence | Remaining gap |
| --- | --- | --- |
| ONB-01 configure phase | `apps/configuration/services/onboarding.py`, `configure_onboarding`, `api/v1/onboarding.py`, `configuration.0005`, `tests/test_onboarding.py`, OpenAPI `1.12.0-rc.1` | Activation phase and the remaining sections listed in HANDOFF; synthetic scenarios A and B |

## Activation lifecycle and synthetic customers

| Requirement | Evidence | Remaining gap |
| --- | --- | --- |
| ONB-01 | `onboarding_sections.py`, `onboarding_activation.py`, `activate_onboarding`, activation API, OpenAPI `1.13.0-rc.1` | Tenant-facing (non-platform) administration remains out of scope until separately qualified |
| SCN-A / SCN-B | `tests/test_customer_scenarios.py` | Distributed worker execution of the same flows (Gate 3) |

Gate 2 status: onboarding, reporting, templates, navigation and both
synthetic customers are qualified. DASH-01 still lacks multi-asset and site
comparison widgets, so Gate 2 remains open.

## Gate 2 functional acceptance evidence

Every functional requirement listed for Gate 2 now has PostgreSQL
qualification evidence: DASH-01, NAV-01, RPT-01/RPT-02, ONB-01, SCN-A and
SCN-B. Formal closure of Gate 2 is recorded by the owner under the
established protocol.

Gate 1 remains open:
- OPS-03 backend coverage is limited to the commissioned SNMPv3 event path,
  plus MQTT and RTU through measurement ingestion.
- Receiver wire runtime and field protocol acceptance belong to the
  independent edge application.

Gates 3 and 4 have not started.

## Gate 3 and Gate 4 qualification traceability (2026-12-01)

| Requirement | Implementation | Verification | Status |
| --- | --- | --- | --- |
| QUAL-03 distributed workers | `scripts/distributed/driver.py`, `compose.distributed.yml`, `config.settings.distributed_qualification` | Run 8, all phases (`c3c172c`) | Qualified at `c3c172c`. Requalified 2026-12-14 at `5767cee`: all 21 phases, uninterrupted (an earlier attempt at `a77a55a` was stopped by host memory pressure and is not evidence) |
| Collector task registration | `CELERY_IMPORTS` in `config/settings/base.py` | `tests/test_celery_registration.py`; run 8 | Qualified |
| QUAL-04 migration and upgrade | `configuration.0005`; `tests/test_onboarding_migration.py` | `-Stage migration-upgrade` (`72c9a2e`) | Qualified; reversal drops onboarding evidence |
| QUAL-05 backup and recovery | `scripts/qualify_recovery.ps1`, `compose.recovery.yml`, `scripts/recovery/driver.py` | Recovery run 1 (`72c9a2e`); current source `cd845e6` on 2026-12-17 (121 tables, 22 classes, PITR RTO 14.31 s) | Qualified on the disposable stack (isolated scale). Constraint, index and sequence comparison added in `204e663`, not yet executed |
| PERF-01 ingestion performance | Set-based latest upsert in `apps/telemetry/services/ingestion.py`; `backend/benchmarks/test_reference_workload.py`; production HTTPS harness `scripts/benchmark_multicontroller_https.py`, `scripts/perf01_sampler.py`, `scripts/perf01_infrastructure.py`, `qualify_production.ps1` profiles and attribution gate (unit-tested in `tests/test_perf01_harness.py` and `tests/test_perf01_attribution.py`; not executed) | `-Stage ingestion` (17 passed); `-Stage performance` at 50 and 500 devices | Measured; full regression pending |

The multi-controller working tree adds v2 BACnet admission in
`apps/edge/admission.py` and grouped ingestion in `apps/edge/services.py`.
Focused disposable Redis checks passed. This evidence does not satisfy QUAL-03
or PERF-01 for the v2 topology. Mounted database, production HTTPS, and
multi-assignment recovery qualification remain pending.
| DEP-01 production stack | `Dockerfile.production`, `compose.production.yml`, `scripts/qualify_production.ps1` | Not executed | Open |

The bulk telemetry change at `0567c0f` leaves the migration history
unchanged since `5cd0dac`. QUAL-03 run 8 covers the prior write path.
The affected collector and replay regression, DEP-01 production
execution, PERF-01 HTTPS and soak measurements, and production-scale
QUAL-05 recovery remain outstanding.

Release database qualification passed at `78354d2`. DEP-01 has
disposable-stack and distinct API rollback evidence. QUAL-03 has current
late-poll and broker-recovery evidence, with a failed overall throughput
phase awaiting verification. The previous QUAL-05 results continue to
apply to the unchanged recovery harness and its tested dataset.

| UI-05 Tenant discovery | `api/v1/auth/views.py::MyTenantsView`, OpenAPI v1.16.0-rc.1 | `tests/test_tenant_discovery.py` focused PostgreSQL pass; full stage pending |

| UI-06 Dashboard editor persistence | `api/v1/workspace_editor.py`, `save_workspace(expected_version=...)`, OpenAPI v1.17.0-rc.1 | `tests/test_workspace_editor.py` focused PostgreSQL pass; full stage pending |
| UI-07 Organization alarm and work-order feeds | `api/v1/operations_feed.py` (reuses `authorized_operation_rows`), OpenAPI v1.18.0-rc.1 | `tests/test_operations_feed.py` focused PostgreSQL; frontend UI-04 alarm test against the isolated backend |
| UI-04 Browser qualification support | `config/settings/ui_qualification.py`, `scripts/seed_ui_qualification.py` (synthetic, idempotent) | Frontend Playwright: 21 passed / 6 skipped (dev server); frontend production-mode browser run, 2026-12-13 (frontend `11422b1`, backend `4110fab` with seed `701d7ab`): 30 passed, 24 intentional desktop-only skips |
| UI-08 Accessible workspace discovery | `api/v1/discovery.py` `MyWorkspacesView` (`PermissionService.memberships` + `ResourceScope`), OpenAPI v1.19.0-rc.1 | `tests/test_discovery.py`: organization, concern, site, building and nested-location grants; expired, future, revoked and absent grants; multiple organizations; tenant, anonymous and switch denials |
| UI-09 Measurement discovery | `MetricBindingsView` (reuses `_authorized_devices` with the BMS telemetry feature and the latest/history telemetry permissions) | `tests/test_discovery.py`: widget kinds per grant, filters, site narrowing, revocation, non-members |
| UI-10 Report definitions and history | `ReportDefinitionsView`, `MyReportRunsView` (`may_run_organization_report`) | `tests/test_discovery.py`: grant required, organization context required, own runs only, foreign definitions excluded |
| UI-11 Global search | `SearchView` (per-type `ResourceScope`, 10 per type, 2–100 characters) | `tests/test_discovery.py`: unreadable types return nothing, truncation flag, input bounds, foreign tenant denied |
| UI-13 Electrical topology | `apps/configuration` `ElectricalNode` and `ElectricalConnection` (migration 0006), `services/electrical_topology.py`, `api/v1/electrical_topology.py`, OpenAPI v1.20.0-rc.1 | `tests/test_electrical_topology.py`: configured states only; per-type latest grant (`NOT_AUTHORIZED`); unmapped and non-GOOD values withheld; provenance mismatch is `NO_DATA`; structure grant required; site narrowing; outsider, non-admin `PUT`, missing site and switch-off denied; validation of cycles, sources, foreign devices, value types, state values, kinds, unknown fields and dangling connections; deactivation without deletion. Frontend `tests/electrical.test.tsx` (mocked): connection-depth layout, explicit statuses, energized-only animation, page states |
| UI-14 Tenant administration | `apps/organizations/services/administration.py`, `api/v1/tenant_admin.py`, OpenAPI v1.21.0-rc.1. Organizations, units, sites and locations keep their existing scoped CRUD routes | `tests/test_tenant_admin.py`: assignable catalog limited to held tenant-domain permissions; role escalation, unknown codes, duplicates and system roles refused; membership creation grants access and revocation removes it at once while keeping the record; escalation, strangers, self-grant and foreign scope refused; future grants withdrawn and validity checked; site-scoped administrators, view-only holders and outsiders refused; site context 400; switch-off 404; audit restricted to the organization and minimal fields; settings validation. Frontend `tests/admin.test.tsx` (mocked) |
| UI-12 Utility-to-dashboard mapping | `UtilityDashboardsView` (published `templates` records, `DashboardTemplate.utility`, `navigation(request)` authorization), OpenAPI v1.19.0-rc.2 | `tests/test_discovery.py`: mapping by template rather than name, non-utility templates excluded, site context, revocation hides dashboards, non-member 403, switch-off 404; frontend `tests/utilities.test.tsx` (mocked) |
| LIC-C01 Vendor online activation queue client | `apps/licensing/transport.py` (`submit_online_activation`, `poll_online_activation`), `license_exchange --submit/--poll` | `tests/test_license_transport.py` (credential header, HTTPS-only, verification on, only `ISSUED` imported, contract and status refusals) | Implemented; the cross-application run is part of TRK-E01 |
| TRK-E01 Four-application synthetic scenario | `tests/test_track_e_integration.py` (opt-in `UMS_QUALIFY_TRACK_E=1`); `ums-license-server/licensing/qualification_server.py`; `ums-edge-collector/ums_edge/qualification.py` | Vendor queue over verified HTTPS, then signed import; collector acknowledges and submits v2 batches over HTTPS with real Redis admission; a tenant reads the latest values over HTTPS; revocation is refused with the buffer kept. Stand-ins: the loopback synthetic BACnet device, the harness vendor approval, and no browser | Passed 2026-12-07 (1 test in 37 s) and again 2026-12-14 at `473ade0` (48 s); see TEST_STRATEGY. Real Redis 429 enforcement is included. This is not browser-level acceptance |
| TRK-E02 Cross-process protocol scenario | `tests/test_track_e_protocols.py` (opt-in); `ums-edge-collector/ums_edge/protocol_qualification.py`; supervisor refusal isolation (`9fda14d`) | Backend publication of Modbus TCP, RTU over TCP, SNMPv3 poll, SNMPv3 inform and MQTT read in a separate collector process and delivered over HTTPS with Redis admission; licensing, tenant, unsupported-option, idempotency, entitlement-removal and revocation negatives | Passed 2026-12-14 (1 test, 180 s, backend `a77a55a`). Loopback stand-ins, no physical serial, no browser |
| TRK-E03 Browser-level four-application scenario | `tests/test_track_e_browser.py` (opt-in `UMS_QUALIFY_TRACK_E_BROWSER=1`); `ums-platform-frontend/e2e/track-e.spec.ts`; recovery coverage `scripts/recovery/driver.py` (`c0e2738`) | **Qualified** 2026-12-17 (backend `7ae8d02`, frontend `cffe9af`): 6/6 `@live`, replay, revocation, 1/1 `@withdrawn`. Covers operator, unauthorized and cross-tenant browser journeys, plus replay, revocation and entitlement withdrawal over HTTPS |
| UI-15 Tenant user invitations | `organizations/0005`, existing invitation services, `api/v1/tenant_invitations.py`, OpenAPI v1.22.0-rc.1 | Mounted PostgreSQL cases cover pending identity, password establishment, expiry, replay, concurrent acceptance, resend, revocation, cross-tenant access, grant changes, legacy identity protection, delivery and migration safety | Backend focused qualification passed. Default off, production provider and complete browser qualification pending |
| LIC-A04 Signed trust and revocation | Backend `licensing/0002`, vendor `licensing/0004`, authenticated queue trust route, offline `license_exchange --import-trust` | Backend PostgreSQL import, rollback, rotation, retirement, expiry and concurrent update tests; vendor PostgreSQL publication and real verifier exchange | Isolated qualification. Production continuity matrix and root deployment remain open |
| UI-10 Rollup revision selection | `GET /api/v1/reports/rollup-revisions/`, OpenAPI v1.23.0-rc.1 | Mounted scenario B uses the same authorization as utility report execution and filters unauthorized source plans | Current production HTTPS browser rerun pending |
