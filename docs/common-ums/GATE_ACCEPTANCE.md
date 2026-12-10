# Gate acceptance records

Each record states what has qualification evidence and what does not.
The owner formally closes a gate; this file prepares that decision and does
not record closure.

## Gate 2 — functional acceptance record (prepared for owner closure)

Qualified on `feature/refactoring` at `5cd0dac`:
- PostgreSQL 17.12: 142 passed and three subtests passed, at 86.65% ordinary
  statement coverage.
- Mounted BMS on TimescaleDB 2.32.1: one passed.

| Requirement | Evidence |
| --- | --- |
| DASH-01 dashboard engine | Equipment, trend, comparison, operations, indicator, rollup, site comparison, distribution and ESG handlers, each with per-source authorization and null-not-zero completeness (`test_equipment_analytics_and_dashboard`, `test_workspace_templates`) |
| NAV-01 dynamic navigation | Template navigation, route-less groups and scopes, filtered by capability, license, permission, scope and release switch |
| 19 dashboard templates | All 19 render validated drafts with readiness. Eight representative templates plus the scenario workspaces were published and read through the mounted router |
| RPT-01 / RPT-02 reporting | Scheduled ownership and slot identity; CSV, XLSX and PDF contents; private downloads; revocation before execution and after generation; equipment, delivery-history and maintenance-plan sources |
| ONB-01 onboarding | Versioned manifest, preview rollback, atomic apply, conflict detection, idempotent reapplication, revisions, export and readiness (`test_onboarding`) |
| Activation and deactivation | Explicit activation of edge, alerts, maintenance and schedules, with preview rollback, idempotent reactivation, deactivation and acknowledgment status (`test_customer_scenarios`) |
| SCN-A, SCN-B | Synthetic BMS and utility customers built entirely from manifests and exercised through the primary router |
| Cross-tenant isolation | Neither customer's users can reach the other's tenant, dashboards or artifacts. Mixed tenant and organization headers are refused |

**Limitations:**
- Template coverage is broad, not exhaustive. Each template was rendered;
  publication and retrieval were exercised for a representative subset
  (executive, electricity, water, steam, equipment monitoring, business
  intelligence, ESG, alerts, maintenance, utility overview and
  environmental/BMS).
- Scenario tests run worker task bodies in-process. Distributed execution is
  Gate 3 evidence.
- Configuration preview rollback covers database state. Activation preview
  likewise rolls back. Because neither publishes broker messages during the
  rolled-back transaction, preview has no asynchronous side effects.

## Gate 1 — acceptance boundary recommendation

| Layer | Owner | Status |
| --- | --- | --- |
| 1. Backend normalized protocol-event processing | This backend | Qualified for the commissioned SNMPv3 event path. Covers observation versus receipt time, endpoint and revision provenance, concurrent deduplication, ordering, recovery matching, suppression and credential revocation. MQTT and Modbus RTU values arrive through qualified measurement ingestion and monitors |
| 2. Independent edge receiver implementation | Edge collector application | Not in this repository |
| 3. Wire-level industrial protocol acceptance | Edge application with field or lab equipment | Not executable here without live equipment, which requires owner approval |

Recommendation: close Gate 1 for the backend at layer 1 and record layers 2
and 3 as external acceptance dependencies of the edge collector deliverable.
Any further normalized event mapping (for example, MQTT-native alarm events)
needs an approved event contract before backend work.

## Gate 3 — technical acceptance record (prepared for owner review)

Evidence: TEST_STRATEGY "Final Gate 3 and Gate 4 qualification" and
`docs/common-ums/evidence/`.

| Requirement | Implementation | Evidence and command | Revision | Measured result | Status |
| --- | --- | --- | --- | --- | --- |
| Distributed alerts and deduplication | `apps.alerts.tasks`, lifecycle service | `qualify_distributed.ps1`, run 8 | `c3c172c` | 10 concurrent evaluations, 1 incident, 1 trigger | Passed |
| Notification delivery | `apps.notifications.tasks` | run 8 | `c3c172c` | Web delivery in 7.02 s; escalation pending | Passed |
| Worker crash recovery | report dispatcher re-offer, late acknowledgment | run 8 (worker-a SIGKILL; worker-b in runs 1–3) | `c3c172c` | Recovered 2.0 s after release, 1 run, 1 artifact | Passed |
| Revocation after queueing | report authorization at generation | run 8 | `c3c172c` | FAILED `REPORT_SCOPE_OR_PARAMETERS`, 0 artifacts | Passed |
| Runtime maintenance and duplicate prevention | `apps.maintenance` | run 8 | `c3c172c` | Beat created the order in 56.04 s; 6 forced concurrent dispatches all returned 0 | Passed |
| Scheduler restart | report slot identity | run 8 | `c3c172c` | 1 run per slot after two Beat restarts | Passed |
| Stale and missing monitors | `measurement_monitor` | run 8 (`monitors`, `missing_window`) | `c3c172c` | No incident from 3 in-window evaluations; first trigger at 66.67 s for a 60 s window; 1 incident; recovered (`TRIGGERED, RESOLVED`) | Passed |
| Concurrent indicator and ESG calculations, authorization revocation | `apps.business.tasks` | run 8 | `c3c172c` | 1 value and 1 result from 8 concurrent tasks; revoked task `PermissionDenied` | Passed |
| Polling activation, late result, watchdog | activation `collection`, `SchedulerService.recover_stale`, collector tasks | run 8 with the Modbus TCP simulator (isolated network, no egress) | `c3c172c` | Expired run `FAILED/STALE_RUN` with 0 late rows; next poll accepted once (2/2); ownership matched; deactivated | Passed after the defect fix below |
| Collector worker task registration (defect) | `CELERY_IMPORTS` | `test_celery_registration.py`; run 8 registration | `c3c172c` | Dedicated collector workers register both poll tasks | Fixed and qualified |
| Redis outage and recovery | Celery retry, durable dispatchers | run 8 | `c3c172c` | 28.5 s outage; publication failed after 19.69 s; reconnect 5.48 s; durable run completed 8.04 s later | Passed |
| Observability | driver snapshots | run 8 (baseline, degraded, post-recovery, post-burst) | `c3c172c` | Queue depths, worker totals, reserved and active tasks, active queues, registered tasks, ping | Passed |
| Ordinary regression | — | `-Stage postgres` | `c3c172c` | 144 passed, 3 subtests, 87% coverage | Passed |
| TimescaleDB | — | `-Stage bms-timescale`, `-Stage timescale` | `c3c172c` | 1 and 2 passed | Passed |
| Migration and upgrade | `configuration.0005` | `-Stage migration-upgrade` | `72c9a2e` | All tables preserved except the documented onboarding-evidence drop; constraints re-enforced; manifest reapplication is a no-op | Passed. **Reversal is not lossless** |
| API compatibility | OpenAPI 1.14.0-rc.1 | `spectacular --validate --fail-on-warn` and diff | `c3c172c` | Identical to the frozen artifact apart from the version. The documented `asset`/`assets` behavior change stands; universal backward compatibility is not claimed | Passed |
| Static security review | — | TEST_STRATEGY | — | Recorded | Done |

Remaining limitations:
- Worker sizing in qualification is two workers with concurrency 1.
- Live industrial equipment was not contacted; the Modbus simulator only.

Gate 3 is technically satisfied on `c3c172c` and awaits owner review and
closure.

At `0567c0f`, the polling task registrations and watchdog checks are
unchanged. The next valid poll and collector replay both use the changed
latest-value write path. Repeat the affected late-result and replay checks
before carrying this technical recommendation forward to the release snapshot.

## Gate 4 — operational acceptance record (open)

| Requirement | Evidence | Revision | Measured result | Status |
| --- | --- | --- | --- | --- |
| Backup integrity, PITR, logical restore, artifacts | `qualify_recovery.ps1`, recovery run 1 | `72c9a2e` | Recovery to the exact target; post-target writes absent; PITR kill-to-verified 20.15 s for 71 MB; logical restore 10.37 s with 0 mismatches; 3/3 artifacts SHA-256 identical | Qualified on the disposable stack |
| RPO 15 min | WAL archiving and PITR drill | `72c9a2e` | Disposable target recovered with 11 archived segments and zero archive failures in that run | Production compliance pending measured recoverable position and owner storage selection |
| RTO 2 h | recovery run 1 | `72c9a2e` | 20 s for 71 MB | Production-size restore-rate measurement pending |
| 72 h edge replay compatibility | idempotent ingestion and receipts | benchmark replay | working tree after `72c9a2e` | 40,000-observation replay inserted 0, 0 errors | Passed at the service level |
| Reference workload (500 × 80 at 30 s) | `-Stage performance` | working tree after `72c9a2e` | 1,673 obs/s (1.25×); 6/6 sweeps under 30 s; acknowledgment p95 643 ms; 0 errors | Measured on the workstation. Production soak pending |
| Ingestion performance defect | set-based latest upsert | working tree after `72c9a2e` | 118 → 400 obs/s in the same mode; focused stage 17 passed | Fixed. Full regression pending (stopped by host memory pressure) |
| Worker, alert, calculation, maintenance and report throughput; backpressure | run 8 `throughput` | `c3c172c` | 14.1, 3.2, 37.0 and 2.5 tasks/s; peak depth 194; queues drained to 0 | Measured. No thresholds approved |
| Production Linux stack | `scripts/qualify_production.ps1`, [evidence](evidence/production-78354d2.json) | `78354d2` application source | 340.8 s, exit 0, teardown 0. Schema gate, TLS, real image rollback, restart and backup profile checked. Separate HTTPS smoke checked private artifact persistence and anonymous denial | Disposable stack qualified |

Gate 4 cannot close until:
- the production stack is qualified;
- the regression of the ingestion fix passes;
- the owner decides on production WAL storage;
- a production-hardware soak and a restore-rate measurement are made, or
  explicitly deferred.

Milestone B remains open.

On 2026-12-03, Windows reported 1.75 GiB available of 15.38 GiB visible,
with 82.57 GiB free on C:. Docker reported a 7.45 GiB limit and about
123 MiB across three running application containers. The disposable
qualification PostgreSQL container was absent. The workstation was below
the requested ~3 GB headroom, so no heavyweight qualification started.
Gates 1 and 2 remain prepared for owner review. Gate 3 evidence remains
attached to its recorded source. DEP-01, PERF-01 and production QUAL-05
evidence remain open.

The latest database regression passed at `78354d2` with 146 ordinary
tests, three subtests, 87% ordinary coverage, one focused BMS test and
two TimescaleDB tests. This qualifies the bulk ingestion database
regression. Distributed requalification and deployment, HTTP load,
and production recovery evidence remain separate acceptance items.

The release distributed run passed the late-poll and restart/recovery
phases. A ten-report throughput timeout caused exit 1. A focused clean
rerun subsequently passed those ten reports and all throughput checks.
These results are separate from the earlier complete run on `c3c172c`.

The HTTPS smoke accepted 80 observations, with receipt and event replay
verified. The 50-device run hit HTTP 429 during setup with the existing
single-source throttle. The 500-device and sustained HTTP workloads,
production-sized recovery, approved WAL target and activation, and
owner gate decisions remain open. The backend is still short of final
release acceptance.

## Product acceptance checkpoint (2026-12-10)

| Boundary | Evidence | Open acceptance |
| --- | --- | --- |
| Tenant provisioning | Mounted invitation API on PostgreSQL, including concurrent acceptance and migration compatibility | Production delivery provider and final browser regression |
| Licensing | Historical Track E HTTPS exchange on backend `49a9551`, vendor `e07ebb7`, collector `aa3856c`. Current trust/revocation suites used the actual verifier and PostgreSQL for both applications | Real HTTPS trust synchronization in the current integrated harness, vendor console browser and production continuity policy |
| Edge wire | Historical Track E BACnet, HTTPS and Redis. Local simulator regression and replay after reopening 1,080,000 observations in the accelerated 250-point profile | Current Track E, backend-driven SNMP/MQTT and normalized events, physical serial qualification, full-capacity and elapsed-duration validation |
| Tenant browser | Real isolated backend and production frontend runs exercise discovery, dashboard editor, reports, auth and invitation work | Current all-width result, active-session permission revocation, complete topology and administration browser coverage |
| Release and recovery | Native ordinary PostgreSQL coverage 86.83%, 217 passing and one Windows credential mode failure | Linux ordinary gate, current-source TimescaleDB and distributed/deployment/load/backpressure/recovery gates |
| Full product | Historical verified HTTPS, service and industrial simulation boundaries | One browser-enabled Track E run displaying actual collector-originated data, generating and acknowledging an alert and completing a private report |

Milestone B remains open. Deployment-specific WAL, provider, licensing
continuity, tenant mapping, RLS and customer cutover decisions remain
under owner control.
