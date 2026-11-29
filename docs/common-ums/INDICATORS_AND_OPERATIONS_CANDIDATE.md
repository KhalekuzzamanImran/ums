# Indicators and operational checks candidate

The owner-qualified 112-test protocol and rollup working tree has a separate
[commit sequence](HANDOFF.md#host-commit-for-the-qualified-working-tree).
This candidate adds source code outside that sequence. It uses existing
tables and has no new database migrations. The backend release settings
remain off by default, including the new `ALERT_API_ENABLED` switch.

## Equipment and measurement checks

- `GET /api/v1/equipment/assets/{asset_id}/readiness/` uses the equipment
  release switch, scope and entitlement. It checks access to every bound
  source before returning role results. A required role must have a valid
  binding and either an acknowledged collector mapping, a matching
  backend polling schedule, or a published commissioning mapping.
  A staged publication identifies configuration readiness. It does
  not establish live equipment communication.
- `GET /api/v1/telemetry/devices/{device_id}/metrics/{metric_id}/freshness/`
  uses the BMS telemetry release switch and the relevant latest numeric or
  state view permission. Supply `max_age_seconds` from 1 through 604,800.
  The result uses recorded tenant, organization, site and location scope
  and distinguishes missing, future-dated, invalid-quality, stale and fresh
  readings. Freshness concerns the latest reading. It does not certify
  protocol connectivity.

## Publish and run indicators

The platform can preview and publish with
`python backend/manage.py configure_indicator manifest.json --actor ADMIN_UUID --organization ORGANIZATION_UUID`.
Add `--publish` to create a definition version. The manifest takes
`code`, `name`, `unit`, `expression`, offset-aware `valid_from`, and
`inputs`. Each named input points to a `device` and `metric` UUID, or
an `asset` UUID and `role`. Asset roles resolve to their device and
measurement when the definition is published. The command preserves the
existing indicator identity and requires increasing version effective times.

Inputs are cumulative or incremental consumption and production periods.
Expressions support addition, subtraction, multiplication, division and
signs, with at most 12 sources, 512 characters, and 64 syntax nodes.
Addition and subtraction require identical engineering units. Output
unit codes may represent products or ratios such as `kwh/kg`.
Arithmetic uses the configured units directly. To express a fraction as a
percentage, specify the scaling explicitly. This engine supplies no fuel
heating values, emissions factors, or equipment-specific assumptions.

`POST /api/v1/analytics/calculations/{formula_id}/results/` takes `start`
and `end` as offset-aware timestamps covering at most 31 days within
the definition's effective interval. The service requires
`business.derived_calculation`, `business.view_derivedmetric` and
`business.add_derivedmetricvalue` with the appropriate device scopes. Each
source also needs its utility entitlement and numeric telemetry permission.
Missing source data yields `INSUFFICIENT_DATA` and a null value.
Division by zero or a result outside storage precision produces
`CALCULATION_ERROR`. Identical computed evidence for the same period
reuses the latest stored result. Recalculation with changed evidence
persists a new result and audit event. Results include the input quantities,
completeness, units, policies, source UUIDs and calculation run UUID.

`GET` on the same path returns authorized results within the selected
period. The optional `limit` is 1–20. Archived results retain their
calculation version and remain subject to current access checks and
recorded provenance. The trusted scheduler can call
`apps.business.tasks.enqueue_closed_indicator` with tenant, organization,
formula and actor UUIDs plus a period length of 60–86,400 seconds. It
enqueues a fixed UTC interval. The worker revalidates memberships and
grants and uses the same computation service. Periodic entries and a
service identity require deployment configuration.

## Publish dashboards and private reports

The existing `configure_workspace` command accepts optional
`indicator_dashboards` alongside the existing `navigation` and
`dashboards` arrays. Each indicator dashboard has a `code`, `label` and
`widgets`. Each widget contains a `code`, `label`, published `formula`
UUID and the existing grid fields `x`, `y`, `width`, `height`.
A workspace can include up to eight indicator dashboards and 20
indicator widgets in total. Dashboards and their widgets are published
through the existing workspace revision workflow.

`GET /api/v1/workspace/indicator-dashboards/` takes the selected period and
returns the layouts whose sources the caller can access. The corresponding
`.../{dashboard}/widgets/{widget}/` route returns authorized saved results
for the period and accepts the same limit as indicator history. Both routes
require the workspace and utility analytics release switches. The original
dashboard endpoints remain available with their original representations.

Create an organization report definition using
`business.period_indicator.v1` with a required string parameter `result`
holding the saved result UUID. The report uses the existing interactive
workflow and supports configured CSV, XLSX and PDF output. Source access
is rechecked at request, background generation, progress and artifact
download. Report artifact handling remains private and tenant-scoped.

## Configure and evaluate numeric alerts

Use `python backend/manage.py configure_numeric_alert manifest.json --actor ADMIN_UUID --organization ORGANIZATION_UUID`
to preview and add `--publish` to save. The manifest declares `code`,
`name`, `device`, `metric`, `severity`, `operator`, decimal-string
`threshold`, `clear_operator`, decimal-string `clear_threshold`,
`duration_seconds` and `clear_duration_seconds`. Use upper or lower
comparisons with a distinct clear boundary. The measurement must configure
`alert_max_age_seconds` and, for nonzero durations, `alert_max_gap_seconds`.
These limits are 1–86,400 seconds.

The trusted `apps.alerts.tasks.evaluate_numeric_rule` task takes tenant
and rule UUIDs and checks `alerts.monitoring`. It uses the latest qualified
numeric observation and bounded history for duration evidence. Unknown,
stale, invalid or insufficiently continuous evidence does not trigger a
threshold or clear it. Configured maintenance windows suppress evaluation
while preserving observations. The rule row lock serializes processing and
the existing active-alert constraint prevents duplicate active alerts.
Manual or automatic resolution requires a new observation to reopen a
threshold. Workers call this task only for explicitly scheduled rules.

`GET /api/v1/alerts/numeric/{alert_id}/` returns a scoped evaluated alert.
`POST` on the same path accepts `{"action":"acknowledge"}` or
`{"action":"resolve"}`. Repeating the same transition is idempotent.
Transitions require current change permission and produce audit records.
These operations do not expose legacy alerts without evaluator provenance.

## Verification and traceability

Local database-independent regression passed 79 tests and three subtests,
with 41 deselected, in 5.27 seconds. Coverage was 51% (7,640 statements,
3,744 missed). The SQLite smoke harness passed 18 focused tests in 17.17
seconds with telemetry.0004 excluded. Dependency lock, Ruff, Django checks,
migration autodetection and strict OpenAPI validation passed. No local
test replaces PostgreSQL or TimescaleDB qualification. The ordinary host
stage collects 118 tests and deselects two TimescaleDB cases.

| Requirement | Evidence | Status |
| --- | --- | --- |
| Equipment readiness and measurement freshness | Operational inventory API and scope tests | Local smoke tested |
| Versioned period calculations, history, worker and scoped source evidence | Indicator service and integration tests | Local smoke tested |
| Indicator dashboards and CSV/XLSX/PDF reports | Workspace and private report integration tests | Local smoke tested |
| Numeric thresholds and scoped alert transitions | Numeric rule task, audited CLI and alert API tests | Local smoke tested |

[OpenAPI v1.2.0-rc.1](openapi/v1.2.0-rc.1-indicators-operations.yaml) adds
the candidate routes. PostgreSQL and focused mounted BMS TimescaleDB
acceptance remain pending. No historical conversion code changed.
Live protocol acceptance, additional report types, broader derived models,
ESG, general alert conditions and escalation, maintenance work orders,
notification delivery, full synthetic acceptance, performance, recovery,
and operational release remain open. Vendor and owner license decisions
are tracked in the [licensing decision record](LICENSING_ARCHITECTURE.md).

## Host qualification and scoped commit

Commit the previously qualified working tree first using the existing
[handoff](HANDOFF.md#host-commit-for-the-qualified-working-tree). Then run
the block below. The focused TimescaleDB stage covers mounted BMS workspace
and reporting behavior because this candidate shares their service paths.

```bash
(
  set -e
  test "$(git branch --show-current)" = feature/refactoring
  test "$(git log -1 --format=%s)" = "feat(ums): commission RTU and event protocols and publish utility rollups"
  git diff --cached --quiet
  bash scripts/qualify_common_ums.sh postgres
  bash scripts/qualify_common_ums.sh bms-timescale
  git add -- backend/api/urls.py \
    backend/api/v1/{indicator_dashboards,indicators,numeric_alerts,operational_inventory}.py \
    backend/apps/alerts/management/{__init__.py,commands/__init__.py,commands/configure_numeric_alert.py} \
    backend/apps/alerts/{tasks.py,services/interactive.py,services/numeric_evaluation.py} \
    backend/apps/business/{tasks.py,management/commands/configure_indicator.py,services/formula_units.py,services/indicators.py} \
    backend/apps/configuration/services/equipment_readiness.py backend/apps/telemetry/services/freshness.py \
    backend/apps/reports/services/{access,core,indicator,interactive,scoped_handlers}.py \
    backend/apps/workspace/{indicator_dashboards,services}.py backend/config/settings/base.py \
    backend/tests/{test_indicators,test_numeric_alerts,test_operational_inventory}.py \
    docs/common-ums/INDICATORS_AND_OPERATIONS_CANDIDATE.md \
    docs/common-ums/openapi/v1.2.0-rc.1-indicators-operations.yaml
  git diff --cached --check
  git diff --cached --stat
  git commit -m "feat(ums): add indicator workflows and scoped operational monitoring"
  git status --short
)
```
