# Qualified equipment commissioning and monitoring

## Publish utility and equipment templates

Use `python backend/manage.py configure_equipment_catalog catalog.json --actor ADMIN_UUID`
to preview the shared catalog and add `--publish` to save it transactionally.
`utilities` accepts any of `ELECTRICITY`, `WATER`, `NATURAL_GAS`, `DIESEL`,
`STEAM`, `COMPRESSED_AIR` and `THERMAL_ENERGY`. The `templates` array accepts
all existing equipment kinds, including the oven, treatment, generation and
distribution variants. Each entry defines its `code`, `name`, `kind`,
`device_model` UUID, nullable shared `profile` UUID, and `roles`.
Each role defines `required`, `semantic`, and an active `unit` code
(null for state). Use a new code when publishing a changed template.
Use the existing `configure_equipment` manifest to add equipment instances
and bind the roles to actual devices and measurements within a site. The
templates carry no customer equipment addresses or measurement identifiers.

## Stage an endpoint

The platform-superuser command uses existing device models, protocol
capabilities, measurement mappings, profiles, and credentials. Each reference
is a public UUID. The selected device and credential must belong to the same
organization in the selected active tenant.

```bash
python backend/manage.py configure_protocol meter.json \
  --actor ADMIN_UUID --tenant TENANT_UUID --device DEVICE_UUID
```

The default previews the manifest without saving it. Add `--stage` to save an
inactive endpoint and, for polling, an inactive assignment. Run the same
manifest with `--publish` to save a checksummed commissioning revision for
the staged endpoint. Repeating publication with identical resolved
configuration returns the existing revision. Neither action creates a
schedule, contacts equipment, activates collection, or publishes secrets.
An existing active endpoint, collector assignment, or schedule requires a
reviewed cutover. Publication records an administrative commissioning
snapshot. The standalone collector contract remains BACnet v1.

| Protocol | Required options | Mappings and collection |
| --- | --- | --- |
| Modbus TCP | `unit_id`, `timeout_seconds`, `max_registers_per_request` | Selected holding or input register reads with supported data type, register length, byte and word ordering, scaling, and engineering unit. Supply a polling profile and a null credential. |
| SNMP polling | `version` (`2c` or `3`), `timeout_seconds`, `retries`, `max_oids_per_request` | Preferred numeric OID mappings with optional scaling or state map. Supply a polling profile and an organization-owned credential UUID of the corresponding type. The configured mapping list must fit one request. |
| MQTT | `tls_enabled`, `clean_session`, `keepalive_seconds` | Use all active model mappings, with literal topics, JSON value paths or text payloads, scaling, and the measurement's configured unit. Set `profile` to null. A credential UUID requires TLS. This stages configuration for the existing message processor. Broker subscription and credential delivery require their own integration. |

This synthetic Modbus TCP example uses the documentation address range.
Supply UUIDs from the target configuration database.

```json
{
  "protocol": "MODBUS_TCP",
  "address": "192.0.2.10",
  "port": 502,
  "credential": null,
  "profile": "00000000-0000-4000-8000-000000000001",
  "options": {"unit_id": 1, "timeout_seconds": 3, "max_registers_per_request": 125},
  "mappings": ["00000000-0000-4000-8000-000000000002"]
}
```

A polling profile must resolve to exactly the selected measurements.
Configure its collection interval and attempt retry count in the profile.
Its timeout must match the endpoint manifest and fit within the collection
interval. SNMP `retries` separately controls retries inside one request.
Create mappings through the existing platform administration before
commissioning. An inactive credential, a foreign credential, unsupported
mapping options, or unresolved compatibility causes validation to fail.

## Equipment role analytics

These PostgreSQL-qualified routes use the existing equipment and utility analytics
switches. Each input requires independent resource scope, feature
entitlement, and telemetry permission. Period endpoints use the historic
tenant, organization, site, and location recorded with the observations.
Use offset-aware `start` and `end` parameters, up to 31 days.

| GET path under `/api/v1/equipment/assets/{asset_id}/analytics/` | Parameters and response |
| --- | --- |
| `period/` | `role` and `operation`: `consumption`, `production`, `observed_peak`, or `interval_demand`. Returns the existing utility period response with source measurement, source device, unit, and completeness. |
| `intensity/` | Distinct `consumption_role` and `production_role`. Returns consumption per unit of production with both input results as provenance. Incomplete inputs or zero production return a null quantity with a reason. |
| `energy-efficiency/` | The same role parameters. Both inputs require supported energy units (Wh, kWh, or MWh). Returns measured energy output divided by energy input as a percent and the original inputs as provenance. Zero input yields null. |
| `runtime/` | `role` bound to a state measurement. Returns running seconds and availability percent with the device, metric, and time bounds. This requires `bms.telemetry` and state history permission on the device. |

Configure monitored availability on the state measurement's metadata. For
example, `{"runtime":{"max_gap_seconds":60,"running":["RUN"],"standby":["IDLE"],"unavailable":["FAULT"]}}`.
The state on the left governs the following interval. Availability is the
fraction of the period in a running or standby state. Both endpoints of the
period must be observed. A gap, repeated timestamp, unknown value, bad
quality, or more than 5,000 state rows makes the result unavailable.
This calculation uses state evidence and excludes any maintenance-calendar
adjustments.

## Publish a dashboard from equipment roles

```bash
python backend/manage.py configure_workspace dashboard.json --equipment-template \
  --actor ADMIN_UUID --organization ORGANIZATION_UUID
```

Use `--publish` for an immutable workspace revision. A manifest supplies
`code`, `label`, a `view` (`equipment`, `utility`, `utility_system` or
`executive`), and up to 30 `widgets`. Each widget contains its `code`,
`label`, `kind`, equipment `asset` UUID and configured `role`. The
template resolves those roles to existing measurement bindings. Republish
after changing the desired binding. Every widget is filtered by current
authorization on its resolved device. Utility kinds include consumption,
production, and observed peak demand (`peak_demand`). Existing numeric,
status, KPI, gauge, chart and table handlers remain available for matching
metrics. Production uses the existing utility widget time range and
response shape.

[Candidate OpenAPI revision](openapi/v1-equipment-analytics-candidate.yaml)

## Qualification

The owner qualified `4642582` on PostgreSQL 17.12 with 104 passing cases,
three passing subtests, two deselected TimescaleDB cases, and 81% coverage
in 57.47 seconds. The command exited 0. The linked OpenAPI artifact keeps
its original filename as recorded in the qualified commit.

Local database-independent regression passed 73 tests and three subtests in
4.27 seconds, with 33 cases deselected. Coverage was 53% (6,168 statements
measured and 2,881 missed). Eight focused smoke tests passed in an isolated
SQLite harness with telemetry.0004 excluded. The smoke tests covered the
platform commands, two tenant configurations, encrypted credential
references, immutable workspaces, and the scoped numerical APIs. The smoke
run does not qualify PostgreSQL locking or migrations.

OpenAPI passed strict validation. All operations and components in the
qualified roles and trends artifact compare equal in the candidate
revision. The candidate adds four paths. Migration autodetection found no
new changes. See [test strategy](TEST_STRATEGY.md) for the owner evidence.

## Remaining scope

Modbus RTU, Modbus RTU over TCP, SNMP trap commissioning, MQTT broker
operation, controlled collector credential delivery, and live cutover
remain open. Utility distribution and site or building rollups require
authoritative, disjoint metering boundaries. Equipment efficiency for non-energy inputs, configured derived calculations,
and their dashboard indicators remain open. The broader onboarding, BI/ESG, alert, notification,
maintenance, additional reporting, and performance and recovery gates are
tracked in the task register.


For the subsequent RTU, SNMP trap, advanced MQTT delivery, and rollup work,
see the [protocol and rollup candidate](PROTOCOL_AND_ROLLUP_CANDIDATE.md).
