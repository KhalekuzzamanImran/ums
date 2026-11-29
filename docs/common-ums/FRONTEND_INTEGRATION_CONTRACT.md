# Frontend integration contract v1

Use the [frozen OpenAPI v1 contract](openapi/v1-57803cf.yaml) for the qualified
checkpoint. The deployed version publishes its schema at `/api/schema/`. The paths below start at
`/api/v1/`. Check the [API inventory](API_INVENTORY.md) for release eligibility.
A disabled route responds with HTTP 404.

## Session and workspace selection

- POST `auth/login/` with `email` and `password` to obtain access and refresh
  JWTs. Use `Authorization: Bearer <access>`. POST `auth/refresh/` with
  `refresh` for renewal. GET `auth/me/` returns the authenticated identity.
  POST `auth/logout/` with the refresh token to revoke it.
- Use a provisioned tenant UUID as `X-Tenant-ID` when listing
  `organizations/`. Select a returned organization UUID and send it as
  `X-Organization-ID` for workspace, device, telemetry, and report requests.
- GET `workspace/options/` returns `units`, `sites`, and `locations`. Each
  collection contains `results` with `public_id` and `name`, plus a
  `truncated` flag. Use `X-Site-ID` to narrow site scope and `X-Location-ID`
  with the selected site to narrow to an exact location. Choice visibility
  depends on the user's grants.

## Navigation and widgets

GET `workspace/navigation/` returns `items` with `code`, `label`, `icon`,
nullable `route`, and nested `children`. Use the configured route key for
client navigation. GET `workspace/dashboards/` returns a `dashboards` array.
Each dashboard contains its `code`, `label`, and `widgets`. Widgets include
`code`, `kind`, `label`, `device`, `metric`, and the grid coordinates and
dimensions `x`, `y`, `width`, `height`.

GET `workspace/dashboards/<dashboard code>/widgets/<widget code>/` loads
data separately from layout. BMS widgets return telemetry `results` and a
`truncated` flag. Utility widgets use `start` and `end` with explicit offsets,
and return the period result described in the API inventory. A null quantity
requires displaying the supplied completeness reason.

## BMS telemetry

Use `bms/devices/<device UUID>/latest/` for current values or
`.../history/` for a period of at most 31 days. History needs `metric`
(the device-model measurement UUID), `start` and `end`; the interval includes
`start` and excludes `end`. `limit` defaults to 100 and can be at most 500.
Read each result's `value`, `observed_at`, `quality`, `unit` and `age_seconds`.
The server reports truncation; a truncated result does not cover the full
requested period. Narrow the request if full coverage is needed.

## Private local reporting

Use organization-wide report context. POST `reports/runs/` with a provisioned
`definition_id`, `output_format`, and `parameters`. Its 202 response has the
run `id`. For a BMS history definition, provide `device`, `metric`, `start`,
and `end` parameters. Allowed formats are configured per definition.

The requester can GET `reports/runs/<run UUID>/` with the same context.
The response contains `run_state`, `output_format`, and nullable
`artifact_id`. Poll while the run is pending, queued or running. Download an
available artifact with GET `reports/artifacts/<artifact UUID>/`, using
the same authorization header. Access and expiry are checked when opening the
file. A run UUID and an artifact UUID identify different resources.

For a failed API call, use the standard `error` envelope where present.
Its `details` property contains the validation or authorization message.

## Request examples and result limits

```bash
curl --fail-with-body -G "$API_ROOT/api/v1/bms/devices/$DEVICE_ID/history/" \
  -H "Authorization: Bearer $ACCESS_TOKEN" \
  -H "X-Tenant-ID: $TENANT_ID" -H "X-Organization-ID: $ORGANIZATION_ID" \
  --data-urlencode "metric=$MEASUREMENT_ID" \
  --data-urlencode "start=$START_ISO" --data-urlencode "end=$END_ISO"
```

Organization, site and device collection endpoints use `count`, `next`,
`previous`, and `results`. Follow `next` with the same context headers.
Workspace option sets and BMS history instead return explicit truncation
flags. Workspace options cap each collection at 200 matches.

Utility period APIs use `analytics/devices/<device UUID>/consumption/`,
`production/`, `peak-demand/`, and `interval-demand/`. Supply the device-model
measurement UUID and an offset-aware start and end. A quantity is encoded as
a decimal string or null. Render the returned unit and completeness together.

A mounted authenticated call may return 400 for invalid input, 401 for a
missing or expired access token, 403 for a denied action, or 404 when a
resource is outside the accessible scope. Preserve the request identifier
from the error envelope when filing a support issue.

## Qualified equipment and trend additions

The [qualified onboarding schema](openapi/v1-bms-onboarding-qualified.yaml)
adds the equipment detail route while preserving the original frozen
contract. The [roles and trends revision](openapi/v1-roles-trends-qualified.yaml)
adds the equipment roles and device trend routes qualified on ordinary PostgreSQL. The roles route returns only bindings whose devices the user
can access independently. Trend routes return fixed-duration buckets
with per-bucket completeness. See the API inventory for parameters and limits.


The additive [v1.1.0-rc.1 candidate](openapi/v1.1.0-rc.1-rollups.yaml)
introduces PostgreSQL-qualified utility rollup reads and trends by published plan UUID. Both
retain the existing JWT and organization context conventions. See the
[rollup contract](PROTOCOL_AND_ROLLUP_CANDIDATE.md) for completeness,
source provenance, and scope behavior.

## ESG and operations candidate

The [OpenAPI v1.3.0-rc.1 candidate](openapi/v1.3.0-rc.1-esg-operations.yaml)
adds these gated paths under the same v1 prefix and tenant context.

- `GET workspace/analytics-dashboards/` lists authorized widgets.
  Fetch data from `workspace/analytics-dashboards/<dashboard>/widgets/<widget>/`
  with offset-aware `start` and `end`. Rollup trends also take
  `bucket_hours`. Keep completeness with any quantity displayed.
- `GET esg/inventories/<revision UUID>/results/` lists results for the
  selected period. POST to the same path with `start` and `end` to
  calculate that period. `GET esg/results/<result UUID>/` retrieves a
  persisted result with its source provenance.
- `GET alerts/instances/?device=<UUID>&active_only=true` lists bounded
  scoped alerts. The detail accepts `acknowledge` and `resolve`. Its
  `events/` subroute presents the occurrence history.
- `GET notifications/inbox/` lists authorized recipient items. POST to
  `notifications/inbox/<delivery UUID>/read/` to mark one as read.
- `GET maintenance/work-orders/?asset=<UUID>` lists work orders. POST to
  the collection to create a corrective order. Detail includes checklist
  status and logs and takes the actions defined in the schema.

Private export sources are listed in the
[candidate documentation](ESG_AND_OPERATIONS_CANDIDATE.md).
