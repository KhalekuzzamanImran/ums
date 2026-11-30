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
