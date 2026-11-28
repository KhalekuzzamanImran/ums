# Frontend integration contract

Use the deployed OpenAPI document at `/api/schema/`. The paths below start at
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
