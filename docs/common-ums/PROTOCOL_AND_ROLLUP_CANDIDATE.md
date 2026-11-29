# Protocol commissioning and utility rollups

The owner passed 112 ordinary PostgreSQL cases for commissioning and
rollups, including the new migrations on the isolated test database.
Commit `05f9e55` preserves that scope together with separately qualified
indicator and operations changes. See the [qualification record](TEST_STRATEGY.md).

## Read-only commissioning

Use `configure_protocol MANIFEST --actor ADMIN_UUID --tenant TENANT_UUID
--device DEVICE_UUID`. The default previews. Use `--stage` for inactive
configuration and `--publish` for a checksummed snapshot. These actions
create no live schedules, socket connections, or collector assignments.

| Protocol | Manifest details |
| --- | --- |
| `MODBUS_RTU` | `address` is a collector-local serial alias, `port` is null, and `gateway` is a site-owned gateway UUID. The options add `baud_rate`, `parity` and `stop_bits` to `unit_id`, `timeout_seconds` and `max_registers_per_request`. Use unit addresses 1–247, 8 data bits, and either no parity with two stop bits or even/odd parity with one. |
| `MODBUS_RTU_TCP` | `address` is a transparent gateway host, `port` is its TCP listener, and `gateway` is the site-owned gateway UUID. Serial parameters stay on the gateway. The snapshot specifies raw RTU ADUs including the CRC-16 trailer across TCP. The existing Modbus TCP scheduler continues using MBAP framing only for its own protocol. |
| `SNMP_TRAP` | `address` is the source IP, `port` the receiver's listening port and `credential` an active local SNMPv3 credential UUID. Set `profile` to null and the model's `can_receive_events` capability to true. Options are `version: "3"`, a receiver alias, and `notifications`. Each notification has an `enterprise_oid`, `notification_oid`, and selected `mappings` using the manifest's varbind mapping UUIDs. |
| `MQTT` | The existing options optionally accept a `delivery` object with `qos`, `allow_retained`, `reconnect_min_seconds`, and `reconnect_max_seconds`. Advanced delivery requires literal topics and JSON mappings with a value and offset-aware event timestamp path. Quality paths are optional and accept only recognized quality codes. |

RTU requires a polling profile. The configured register mappings remain
read-only, with function codes 3 and 4, validated word/register widths,
engineering units, and scaling. The profile supplies interval, timeout and
retry limits. A gateway is limited to one outstanding request. Serial peers
share the same baud/parity/stop settings and both transports reject duplicate
unit addresses on a bus. The independent collector must honor that concurrency
and framing contract. Live RTU collection is still pending.

### Trusted event adapters

An authenticated SNMPv3 receiver supplies tenant, endpoint, receiver alias,
verified credential UUID, published checksum, durable receiver event UUID,
source IP and port, enterprise and notification OIDs, and a dictionary of
varbinds keyed by numeric OID. The backend pins ownership and validates the
published profile before scaling values and persisting the normalized event.
A repeat event ID with the same normalized content is idempotent. Changed
content is rejected. Scoped rules are evaluated once. Applicable maintenance
windows can suppress alert creation while retaining the event. The wire
listener and SNMPv3 authentication remain at the receiver boundary.

The MQTT processor accepts an internal broker callback carrying tenant,
endpoint, topic, byte payload, revision checksum, QoS and retained flag.
Advanced processing checks the published subscription, rejects topic
wildcards, rejects retained messages unless permitted, and requires matching
endpoint and mapping revisions. Offsets are normalized to UTC. An identical
measurement timestamp preserves the same telemetry event key on replay.
Published QoS is a maximum and the reconnect bounds are instructions for
the broker adapter. No broker client starts from this configuration. Broker
connectivity and device reachability are distinct from message freshness.
The backend does not infer either connectivity signal from replayed data.

The HTTP v1 protocol catalog retains its original enum and representation.
New commissioning capabilities are managed through platform configuration
and the commissioning command.

## Publish a metering plan

```bash
python backend/manage.py configure_utility_rollup feed.json \
  --actor ADMIN_UUID --organization ORGANIZATION_UUID
```

Add `--publish` to get an immutable revision UUID. The manifest requires
`code`, a `utility` UUID, `operation` (`consumption` or `production`), target
`unit` code, `scope` and `meters`. Scope contains `kind` and public UUID
`id`. Supported kinds are `organization`, `concern`, `site`, `building`,
`floor`, `system` and `equipment`. Building and floor scopes use the
existing physical location hierarchy and matching location types. Equipment
and system scopes require validated measurement-role membership.

Each meter has a `device` UUID, `metric` UUID and a `boundary` path of
one to eight codes representing the actual metering topology. The plan rejects
duplicates and ancestor/descendant overlaps. Provide reviewed physical
memberships and distinct boundaries. For example, `["feed"]` overlaps
`["feed", "compressors"]`; `["feed", "lighting"]` and
`["feed", "compressors"]` can be used together. Each plan selects one utility
category and one calculation operation. Only explicitly selected sources
contribute. Conversions are limited to identical units or Wh/kWh/MWh with
energy dimensions. The published revision pins measurement semantics, unit
conversion, measurement policy, and recorded device scope.

Read `GET /api/v1/analytics/rollups/{revision_id}/` with offset-aware
`start` and `end` and ordinary tenant and organization headers. The trend
route appends `trend/` and requires `bucket_hours`. Limits are 24 sources,
31 days, 5,000 readings per source, and up to 62 fixed-duration buckets.
Percent shares are provided only for complete, positive totals. Site totals compare the authorized contributions within the selected plan.
Sources also include site and location UUIDs.

The result is complete when all authorized sources are complete. If a
source has no usable readings, totals are unavailable by default.
`allow_partial=true` returns an explicitly partial total when at least one
source has usable data. An unauthorized source always blocks the request
and returns no arithmetic or source details. Data retrieval checks historical
observation ownership independently for every source.

[OpenAPI contract v1.1.0-rc.1](openapi/v1.1.0-rc.1-rollups.yaml)
