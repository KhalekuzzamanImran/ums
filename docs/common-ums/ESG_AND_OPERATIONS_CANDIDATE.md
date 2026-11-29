# ESG and operations candidate

The latest durable qualified checkpoint is `05f9e55`. This candidate adds
emissions inventories, measurement monitors, reliable notification delivery,
work orders, and new dashboard and report sources. The settings controlling
the new APIs, SMTP delivery, and recurring jobs default to false. See the
[versioned OpenAPI candidate](openapi/v1.3.0-rc.1-esg-operations.yaml).

## Configuration and operation

| Domain | Configuration | Behavior and scope |
| --- | --- | --- |
| ESG | Create a sourced factor in platform administration. Use `configure_emission_inventory MANIFEST --actor ADMIN_UUID --organization ORGANIZATION_UUID` to preview. Add `--publish` to create an immutable revision. | The inventory declares Scope 1 direct, Scope 2 location or market, or Scope 3 activity accounting. It uses published consumption boundaries with explicit units and source validity. An optional production boundary enables intensity, and a target applies only to its configured period. Each calculation saves factor, plan, period and input evidence. Missing evidence produces a null total, and completeness is visible. |
| Measurement monitoring | Preview with `configure_measurement_monitor MANIFEST --actor ADMIN_UUID --organization ORGANIZATION_UUID`. Add `--publish` for a new scoped rule. | Monitors missing, stale, communication-error and abnormal-state conditions. Each rule declares an evaluation interval and evidence age limit. Maintains one active incident and preserves occurrence history, including recovery. Uses observation ownership and active maintenance windows. |
| Notification routing | Platform admin configures organization-owned channels, preferences, templates, groups, user or role targets, and routes. | Routes by event, minimum severity and resource scope. Delay and acknowledgment-aware suppression are optional. Workers revalidate recipient scope, entitlements, preferences and maintenance windows before dispatch. Web inbox access is recipient-only. SMTP uses Django SMTP settings with a configured TLS transport. External acceptance requires a provider reference. Provider-safe retries use the same idempotency key, and expired claims are fenced. Delivery status `SENT` records provider acceptance. |
| Maintenance | Preview with `configure_maintenance_plan MANIFEST --actor ADMIN_UUID --organization ORGANIZATION_UUID`. Add `--publish` for an audited time-based recurring plan. | A plan binds an equipment asset, an offset-aware anchor, an interval in days and a checklist. Preventive work orders are unique per plan and due date. Corrective orders can be created through the scoped API. Assignment, checklist completion, work logs, closing notes and equipment windows are audited operations. |
| Dashboards | Publish the optional `analytics_dashboards` section through `configure_workspace`. | Widgets bind a published metering plan or emissions inventory by revision UUID. Available kinds are `rollup_total`, `rollup_trend` and `emissions`. Listing and widget reads each recheck the relevant sources. |

Emissions results require the existing utility entitlements plus
`business.emissions` and the emissions result action. Notification routes
require both `alerts.monitoring` and `notifications.delivery`. Work-order
actions require `maintenance.work_orders` and the corresponding view, add
or change grant. Declare these features in the tenant capability catalog
and signed entitlements for synthetic qualification. Existing telemetry,
workspaces, and collection ownership retain their earlier contracts.

## Private report sources

| Handler | Required parameters |
| --- | --- |
| `utility.rollup_period.v1` | `revision`, `start`, `end` |
| `esg.emission_result.v1` | `result` |
| `operations.alert_history.v1` | `alert` |
| `operations.work_order.v1` | `order` |

Use the existing private report definitions and CSV, XLSX and PDF exporters.
The registered sources check report and underlying domain authorization at
request, execution, progress and download. Existing artifact expiry and
bounded exports apply. Configure formats in each report definition.

## Qualification scope

The schema adds 11 paths. Strict OpenAPI generation passed and structural
comparison preserved every prior operation and component across six frozen
schemas. Runtime tests cover the scoped routes, permitted use, revocation
and cross-tenant denials in the affected domains. The migration set is
`alerts.0004`, `business.0005`, `maintenance.0001`, and
`notifications.0003` through `0005`.

See [the handoff](HANDOFF.md) for the consolidated qualification and Git
checkpoint. Full customer acceptance, actual workers, vendor SMS and final
delivery receipts, equipment-runtime maintenance scheduling, broader
operational dashboards and scheduled reports, performance, and recovery
still require evidence or implementation.
