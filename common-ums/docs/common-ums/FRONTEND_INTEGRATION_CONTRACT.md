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

## Equipment analytics widgets (v1.9.0-rc.1)

The [OpenAPI v1.9.0-rc.1 candidate](openapi/v1.9.0-rc.1-equipment-analytics-dashboards.yaml)
adds `GET workspace/equipment-analytics-dashboards/` and
`GET workspace/equipment-analytics-dashboards/<dashboard>/widgets/<widget>/`.
Workspace manifests publish them under `equipment_analytics_dashboards`.
Each widget binds one equipment asset UUID and template measurement roles.

| Kind | Bindings | Reused service | Value and unit |
| --- | --- | --- | --- |
| `runtime` | `role` (state) | equipment runtime | running seconds, `s` |
| `availability` | `role` (state) | equipment runtime | running+standby share, `%` |
| `energy_efficiency` | `consumption_role`, `production_role` (Wh/kWh/MWh) | equipment energy efficiency | output/input, `%`; also electrical generation efficiency |
| `intensity` | `consumption_role`, `production_role` | consumption intensity | consumption per production, composite unit; water, fuel and production intensity |
| `energy_intensity` | consumption role with energy dimension | consumption intensity | composite unit |
| `specific_fuel_consumption` | mass/volume fuel role, energy output role | consumption intensity | e.g. `m3/kWh` |
| `readiness` | none | equipment readiness | `value` null; `completeness` is `CONFIGURED`/`NOT_CONFIGURED`; per-role `roles` |
| `freshness` | `role`, `max_age_seconds` (1–604,800) | measurement freshness | age in `s`; `completeness` is `FRESH`, `STALE`, `MISSING`, `INVALID_QUALITY` or `FUTURE_TIMESTAMP` |

Period kinds require `start` and `end` and return 400 without them.
Readiness and freshness are evaluated at request time and ignore a period.
`value` is a decimal string and is exact only when `completeness` is
`COMPLETE` (or `FRESH` for freshness). Otherwise `value` is null — for
example `NO_DATA`, `MISSING_BOUNDARY`, `GAP_OR_ORDER`, `QUALITY`,
`UNKNOWN_STATE`, `ROW_LIMIT`, `INCOMPLETE_INPUT`, `ZERO_PRODUCTION` or
`ZERO_CONSUMPTION`. Display the completeness with the value; never render
null as zero. `sources` lists each input role with its device, measurement,
quantity and completeness for provenance.

The listing returns only widgets whose every source the user can currently
read, using the same checks as the data route. A widget whose source grant,
licensed feature or release switch is removed disappears from the listing
and its data route returns 404.

## Dashboard templates, navigation groups and display hints (v1.10.0-rc.1)

[OpenAPI v1.10.0-rc.1](openapi/v1.10.0-rc.1-dashboard-templates.yaml) is
additive to 1.9.0-rc.1.

- **Template-generated dashboards are ordinary dashboards.** A template
  instance with code `X` produces dashboards with code `X` in each dashboard
  group it uses (`dashboards`, `indicator_dashboards`, `analytics_dashboards`,
  `operations_dashboards`, `equipment_analytics_dashboards`). It also produces
  a navigation item `template.X` whose `route` selects the page. Open the
  dashboards whose code is the navigation code without the `template.` prefix.
- **Navigation groups** (`template_group.<code>`) have a null `route` and are
  returned only when at least one child is visible.
- **Navigation `scopes`** limit an item to organization, site or location
  context. For example, the executive template is organization-only and is
  hidden when `X-Site-ID` or `X-Location-ID` is supplied.
- **Every widget definition may carry an optional `display` object**:
  - `refresh_seconds`: 5–86,400
  - `time_range_hours`: 1–744
  - `decimals`: 0–6
  - `format`: one of `number`, `percent`, `duration`, `state`
  - `thresholds`: up to five entries of `{value, level}`, where `level` is
    `warning` or `critical`

  These are presentation hints only. Units, values and completeness always
  come from the data route.
- **Navigation visibility is not authorization.** Every widget data route
  re-authorizes its own sources.

## Trend and recent-event widgets (v1.11.0-rc.1)

[OpenAPI v1.11.0-rc.1](openapi/v1.11.0-rc.1-trend-widgets.yaml) is additive
to 1.10.0-rc.1.

**Equipment widgets** gain four kinds: `runtime_trend`, `availability_trend`,
`efficiency_trend` and `intensity_trend`. They use the same bindings as
their single-period kinds.
- Pass `bucket_hours` (1–744) with `start` and `end`. The period must divide
  into 1–62 whole buckets.
- `bucket_hours` is rejected (400) for non-trend kinds and required for
  trend kinds.
- The response sets `value` to null and returns `buckets`. Each bucket has
  `start`, `end`, `value` and its own `completeness`.
- The top-level `completeness` is `COMPLETE` only when every bucket is
  complete; otherwise it is `PARTIAL`.
- A bucket without valid data has a null value, never zero.

**Operations widgets** gain two kinds, configured with `filters` only:
- `alert_trend` adds `bucket_hours` to the filters. The lookback must divide
  into 1–62 buckets ending at request time. It returns `counts.triggered` and
  `buckets` with exact counts of `TRIGGERED` occurrences of authorized alerts.
- `recent_alerts` returns an exact `counts.total`, the newest 10 authorized
  alerts in `items`, and `truncated: true` when more exist.

The equipment widget-kind enum gained values. Clients must tolerate unknown
`kind` values and skip widgets they cannot render. Existing published
workspaces are unaffected until a revision uses the new kinds.

## Onboarding administration (v1.12.0-rc.1)

The platform-superuser routes `POST onboarding/preview/`,
`POST onboarding/apply/`,
`GET onboarding/organizations/<organization UUID>/export/` and
`GET onboarding/organizations/<organization UUID>/history/` accept and return
`common_ums.onboarding.v1` manifests. Apply returns 201 when anything was
created and 200 for an unchanged reapplication. These routes are for platform
administration tools, not tenant end users.

## Onboarding activation (v1.13.0-rc.1)

The platform-superuser routes `POST onboarding/activation/preview/` and
`POST onboarding/activation/apply/` accept `{"manifest": <common_ums.activation.v1>}`.
Apply responses carry `Cache-Control: no-store`. Any `collector_credentials`
are returned exactly once and must be delivered to the collector host
securely.

## Comparison widgets (v1.14.0-rc.1)

[OpenAPI v1.14.0-rc.1](openapi/v1.14.0-rc.1-comparisons.yaml) adds:

- **Equipment comparison kinds:** `runtime_comparison`,
  `availability_comparison`, `efficiency_comparison` and
  `intensity_comparison`.
  - They bind `assets`, a list of 2 to 10 distinct UUIDs, plus the roles of
    the base kind. They do not have `asset`.
  - Each asset is computed and authorized exactly as the single-asset kind
    would be.
  - The data response has `value: null` and a `comparison` list with an
    `asset`, `value`, `unit` and `completeness` entry per asset.
  - The top-level `completeness` is `COMPLETE` only when every entry is
    complete; otherwise it is `PARTIAL`.
  - A comparison is listed and readable only while every compared asset is
    readable by the user.
  - Intensity comparisons require identical units across assets at
    publication.
- **Analytics kinds:** `site_comparison` and `utility_distribution`. They
  return the rollup result already defined for `rollup_total`: the per-site
  `sites` rows and per-source `share_percent` values.

**Compatibility note.** In `EquipmentAnalyticsWidgetDefinition`, `asset` is
no longer required, because comparison widgets carry `assets` instead.
Widgets of every earlier kind still carry `asset`. Clients must branch on
`kind`, and must tolerate the extended `EquipmentAnalyticsWidgetKind`
enumeration. All other 1.13.0-rc.1 paths, operations and components are
unchanged.

### Equipment widget shape compatibility (1.14.0-rc.1 review)

Equipment widget definitions are discriminated by `kind`:

| Kind family | Carries | Never carries |
| --- | --- | --- |
| Single-asset kinds (`runtime`, `availability`, `energy_efficiency`, `intensity`, `energy_intensity`, `specific_fuel_consumption`, `readiness`, `freshness` and the four `*_trend` kinds) | `asset` | `assets` |
| Comparison kinds (`*_comparison`) | `assets` (2–10) | `asset` |

**Effect on existing clients:**
- Existing single-asset widgets keep exactly their 1.9.0–1.13.0 request and
  response shape, including `asset` in the listing. Their data responses have
  `comparison: null`.
- A 1.13.0 client that treats `asset` as always present is safe as long as
  the workspace publishes no comparison widgets.
- When comparisons are published, such a client must branch on `kind` or
  skip unknown kinds. The schema change from required `asset` to optional
  `asset` is therefore a behavioral change, not a transparent extension.

Publication rejects:
- a comparison that also declares `asset`;
- a single-asset widget that declares `assets`;
- a comparison without `assets`.

`test_equipment_comparisons_site_comparison_and_distribution` covers all
three rejections and the listing shapes of both families.

## Tenant discovery (v1.16.0-rc.1, UI-05)

[OpenAPI v1.16.0-rc.1](openapi/v1.16.0-rc.1-tenant-discovery.yaml) is
additive to 1.15.0-rc.1. It adds one path and the `AccessibleTenant` and
`AccessibleTenants` components. Nothing else changed.

- `GET auth/me/tenants/` requires a bearer access token and no tenant
  header. A supplied `X-Tenant-ID` is ignored. It returns
  `{"tenants": [{"public_id", "code", "name"}], "truncated": bool}`,
  ordered by name and capped at 200.
- A tenant is listed only under the rule `X-Tenant-ID` resolution already
  enforces: active user, active tenant and an `ACTIVE` membership inside its
  `valid_from`/`valid_to` window. Expired, not-yet-valid, revoked and
  suspended-tenant memberships are omitted. Inactive identities get 401.
- Platform superusers follow the same membership rule, because tenant-scoped
  APIs give them no implicit tenant access.
- Listing grants nothing. Every later request is still authorized by
  tenant, organization and resource grants. The response is `no-store`.
- The route sits behind the default-off `TENANT_DISCOVERY_API_ENABLED` switch.
  While the switch is off it returns 404, and clients fall back to entering a
  provisioned tenant UUID.

## Workspace revision editing (v1.17.0-rc.1, UI-06)

[OpenAPI v1.17.0-rc.1](openapi/v1.17.0-rc.1-workspace-editor.yaml) is
additive to 1.16.0-rc.1. It adds one path and three components.

- `GET workspace/revisions/` returns `latest` and `published`, each either
  null or `{public_id, version, published_at, created_at, definition}`.
  Drafts are revisions with a null `published_at`. Published and draft
  revisions stay distinct and immutable.
- `POST workspace/revisions/` takes `{definition, base_version, publish}`.
  `base_version` is the `latest.version` the editor loaded, or null when none
  existed. The server compares it after locking the organization. A stale
  value returns **409** with `latest_version` and persists nothing. A valid
  request returns **201** and appends a new revision. `publish: true` makes
  it the published revision.
- The definition is validated by the same `save_workspace` service as the
  `configure_workspace` command: declared routes, kinds, layout overlap and
  organization-owned device and measurement bindings. A failure returns 400.
- Access is limited to platform superusers with a current membership in the
  tenant, in organization context only. Site or location context returns 403.
  Writes are audited as `DRAFT` and `PUBLISH`. The switch
  `WORKSPACE_EDITOR_API_ENABLED` is default off.
- Discarding unsaved changes is client-side: reload `latest`. No delete or
  rollback operation exists. To restore an earlier layout, publish its
  definition as a new revision.

## Operations feeds (v1.18.0-rc.1, UI-07)

[OpenAPI v1.18.0-rc.1](openapi/v1.18.0-rc.1-operations-feed.yaml) is
additive to 1.17.0-rc.1. It adds two paths and two components. The frozen v1
lists alerts per device (`alerts/instances/?device=`) and work orders per
asset. Alarm and maintenance screens need one list for the whole selected
scope.

- `GET alerts/feed/` returns `{results, total, truncated}`. Rows use the
  existing `NumericAlertResult` shape and come newest first. `total` is the
  exact authorized count. `results` holds at most 100 rows.
- Alert filters: `lookback_hours` (1–744, default 168), `site`, `location`,
  `status`, `severity`, `acknowledgment` (`acknowledged` or
  `unacknowledged`) and `active_only`.
- `GET maintenance/work-orders/feed/` returns `{results, total, truncated}`
  of `WorkOrderSummary`, ordered by due date.
- Work-order filters: `lookback_hours` (on creation time), `site`,
  `location`, `status` and `due` (`overdue` or `upcoming`).
- Rows come from `authorized_operation_rows`, the service behind
  operational dashboard widgets. It requires current tenant membership and
  the effective capability, and narrows action grants to the granted sites
  and locations. It applies the request's site and location context and
  matches persisted provenance exactly.
- Superusers get no implicit access.
- Status codes:
  - 400: an unknown filter value, or a site or location outside the
    organization.
  - 403: no grant, or a filter outside the grants.
- Switches: `OPERATIONS_FEED_API_ENABLED`, plus `ALERT_API_ENABLED` for
  alerts or `MAINTENANCE_API_ENABLED` for work orders. All are default off,
  and the route returns 404 while any required switch is off.
- Responses are `no-store`.

## Discovery (v1.19.0-rc.1, UI-08..UI-11)

All discovery routes are behind `DISCOVERY_API_ENABLED`, answer
`Cache-Control: private, no-store`, and grant nothing. Every later read is
re-authorized.

### `GET auth/me/workspaces/`

Send the `X-Tenant-ID` header. The response is:

```
{organizations: [{id, code, name, access, units, sites, locations, truncated}], truncated}
```

- `access` is `ORGANIZATION` or `RESTRICTED`.
- Units, sites and locations are `{id, code, name, parent, granted}`.
  Locations also carry `site`.
- A site with `granted: false` is a navigation container for a location
  grant. Select it together with the granted location.
- `parent` is null when the parent is outside the accessible set.
- At most 500 nodes per type and 50 organizations are returned.

### `GET metric-bindings/`

Requires organization headers. Optional parameters: `site`, `location`,
`device`, `value_type` (`NUMERIC` or `STATE`), `q` and `page`. The response
is:

```
{results: [{device: {id, code, name, site, location}, metric: {id, code, name, value_type, unit}, widget_kinds: [...]}], page, has_next}
```

`metric.id` is the device-model metric UUID used in widget bindings.
`widget_kinds` lists only the kinds whose grants the caller holds.

### Reports

`GET reports/definitions/` returns:

```
{results: [{id, code, name, description, data_source, allowed_formats, default_format, requires_period, parameters: [{key, label, data_type, required, default, validation}]}]}
```

`GET reports/runs/mine/` returns:

```
{results: [{id, definition: {id, name}, run_state, output_format, requested_at, finished_at, row_count, error_code, artifact_id}]}
```

Both routes need organization context (no site header) and the
`reports.add_reportrun` grant.

### `GET search/?q=`

`q` is 2–100 characters. The response is:

```
{results: [{type, id, code, name, site, location}], truncated: [types]}
```

`type` is `location`, `device`, `equipment` or `controller`. Each type
returns at most 10 hits, and only within the caller's view grant for that
type.

### `GET workspace/utility-dashboards/` (v1.19.0-rc.2, UI-12)

Requires organization headers. Site and location headers are optional. The
response is:

```
{results: [{utility: {id, code, name, description}, dashboards: [{code, label, template}]}]}
```

- Every active catalog utility is listed.
- A dashboard is linked when a published template instance uses a template
  that declares that utility. Labels are never matched.
- Dashboards appear only where workspace navigation shows them to the
  caller in the current context. Revoked grants remove them.
- Open a dashboard at `/dashboards/<code>`.

## Electrical topology (v1.20.0-rc.1, UI-13)

The route is behind `ELECTRICAL_TOPOLOGY_API_ENABLED`, which is off by
default.

### `GET electrical/topology/`

Send tenant, organization and site headers. A location header, or no site,
returns 400. Requires `configuration.view_electricalnode` granted for the
site, and a current tenant membership. The response is:

```
{site: {id, code, name}, configured,
 nodes: [{id, code, name, kind, location, device, state, state_status, state_observed_at,
          reading: {value, unit, observed_at, status}}],
 connections: [{id, upstream, downstream}]}
```

- `kind` is one of `GRID`, `GENERATOR`, `SOLAR`, `STORAGE`, `TRANSFORMER`,
  `MAIN_DISTRIBUTION`, `DISTRIBUTION_BOARD`, `FEEDER`, `BUILDING` or
  `LOAD`.
- Connections are directed: power flows from `upstream` to `downstream`.
  The graph is acyclic, and sources have no upstream.
- `state` is `energized`, `de_energized` or `unknown`. It comes only from
  the node's configured state measurement and its declared energized and
  de-energized values.
- `state_status` and `reading.status` explain every missing value:
  - `NOT_CONFIGURED`;
  - `NOT_AUTHORIZED` (no latest grant of that value type);
  - `NO_DATA` (including observations recorded for another scope);
  - `NOT_GOOD_QUALITY` (the value is withheld);
  - `UNMAPPED_VALUE` (state only).
- Readings use the BMS telemetry read path (`read_bms`), the same path as
  latest widgets, and are currently BACnet/IP observations. Nothing is
  inferred from other meters.

### `PUT electrical/topology/` (platform administrators only)

Send the `X-Site-ID` header. The body is:

```
{nodes: [{code, name, kind, location?, device?, power_metric?, state_metric?, energized_values?, de_energized_values?, order?}],
 connections: [{upstream, downstream}]}
```

Codes in connections refer to node codes. The response is
`{nodes, connections}`.

- Validation refuses:
  - devices, locations or measurements outside the site, the device model
    or the value type;
  - cycles, loops, repeated connections and connections into sources;
  - a value declared both energized and de-energized;
  - undeclared fields;
  - more than 200 nodes or 400 connections.
- Removed elements are deactivated, never deleted.
- Each change is audited (`CONFIGURATION/ELECTRICAL_TOPOLOGY`).
- The frontend proxy does not forward `PUT` for this route.

## Tenant organization administration (v1.21.0-rc.1, UI-14)

All routes are behind `TENANT_ADMIN_API_ENABLED`, which is off by default.

- Send organization headers only. A site header returns 400.
- Every route requires a current tenant membership and an
  organization-wide grant of the matching model permission.
- Responses are `private, no-store`.

| Route | Method | Permission |
| --- | --- | --- |
| `admin/permissions/` | GET | `organizations.view_role`; lists only the tenant-domain permissions the caller holds organization-wide |
| `admin/roles/` | GET, POST | `view_role`, `add_role` |
| `admin/roles/<id>/` | PATCH | `change_role` (name, description, permissions, active) |
| `admin/memberships/` | GET (`q`, `role`, `page`), POST | `view_organizationmembership`, `add_organizationmembership` |
| `admin/memberships/<id>/` | PATCH | `change_organizationmembership` (role, `valid_from`, `valid_to`) |
| `admin/memberships/<id>/revoke/` | POST | `change_organizationmembership` |
| `admin/audit/` | GET (`category`, `action`, `outcome`, `actor`, `since`, `until`, `page`) | `audit.view_auditevent` |
| `admin/organization/` | GET, PATCH (name, description, IANA timezone) | `view_organization`, `change_organization` |

Rules:

- **No escalation.** A role or membership may carry only permissions the
  caller holds organization-wide. Permissions from the users, tenancy,
  licensing, capabilities, credentials and edge apps are never assignable.
  Editing a role or membership that exceeds the caller's reach is refused.
- **No self-administration.** Callers cannot create, change or revoke their
  own memberships.
- **Existing members only.** Assignees must already be current members of
  the tenant. No accounts are created and nothing is sent.
- **Revocation fails closed.** It ends validity now, or withdraws a grant
  that has not started. Nothing is deleted.
- **Audited.** Every change is written as `ADMINISTRATION/*`.
- **Minimal audit listing.** It omits source IP, user agent, change
  payloads and metadata.
- The frontend proxy forwards `PATCH` only for `admin/roles/<id>/`,
  `admin/memberships/<id>/` and `admin/organization/`.

## Tenant user invitations (UI-15)

OpenAPI `v1.22.0-rc.1` adds invitation routes behind the default-off
`TENANT_INVITATIONS_API_ENABLED` setting. Administration uses
`X-Tenant-ID` and `X-Organization-ID` and requires organization-wide grants.

- `GET /api/v1/admin/invitations/` lists invitations with page and status
  filters. `GET .../<id>/` returns a record within the current organization.
- `GET /api/v1/admin/invitations/roles/` lists the active organization
  roles the caller can grant. `POST .../invitations/` takes `email`, a
  role UUID and an optional hierarchy scope (organization, unit, site or
  location). The server verifies scope and the caller's actual grants.
- `POST .../<id>/resend/` replaces the current token.
  `POST .../<id>/revoke/` invalidates it.
- `POST /api/v1/auth/invitations/preview/` takes a token in the JSON body
  and returns the email, organization, account mode and expiration.
  `POST /api/v1/auth/invitations/accept/` takes the token, password and
  optional names. It revalidates the inviter's permissions and atomically
  applies the grant. Use normal login after acceptance. Password creation
  requires at least 12 characters and rejects common passwords.
- A pending new identity stays inactive and has no usable password until
  acceptance. Existing identities authenticate with their current password
  and retain their credentials, profile and other tenant memberships.
- Activation tokens are single use and stored only as SHA-256 digests.
  Expired, revoked, superseded and consumed tokens receive the same 404.
  The browser removes the URL fragment and posts the token in the body.
  Invitation lists and detail responses never return activation links.
- Delivery defaults to `none`. In explicitly authorized `manual` mode
  the create or resend response contains a one-time HTTPS activation link
  with a fragment token. `synthetic` delivery is restricted to isolated
  test settings. Production provider selection is outstanding.

## Utility report revision selection (UI-10)

OpenAPI `v1.23.0-rc.1` adds
`GET /api/v1/reports/rollup-revisions/` when discovery and utility analytics
are enabled. The endpoint requires organization report authorization and
uses the same all-source authorization as the utility report executor.
An optional `q` parameter filters revision codes. The endpoint checks up
to 100 newest matches and returns only authorized IDs, codes, revision
numbers and utility codes. The browser sends the chosen ID in the existing
report `revision` parameter.
