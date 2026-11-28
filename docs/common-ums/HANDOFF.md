# Common UMS handoff

The owner committed the previous release work as `a0871bc` on
`feature/refactoring`. The 85-test isolated PostgreSQL run passed with
three subtests and 78% coverage. The work below extends that checkpoint
with historical composite keys, dedicated hypertable tests, platform
license status, and utility period APIs and widgets. Run `bash scripts/qualify_common_ums.sh` from the host before changing release settings.

## Organization mapping workflow

On a qualified disposable database, inventory with
`python backend/manage.py map_organizations --inventory`. Build a JSON array
with one row per unmapped organization. Each row carries the public UUID
fields `organization_id` and `tenant_id`. Preview with
`python backend/manage.py map_organizations --mapping reviewed-map.json`.
Applying that file additionally requires `--apply --actor ADMIN_UUID`.
Platform administrators can create tenants in Django admin and run
`python backend/manage.py set_tenant_membership --tenant TENANT_UUID --user USER_UUID --actor ADMIN_UUID --status ACTIVE`.
Lifecycle changes through this command are audited. Ordinary domain API
requests require `X-Tenant-ID`, and resource routes also require
`X-Organization-ID`. They accept the optional `X-Site-ID` and
`X-Location-ID` headers where applicable. Plan client rollout and initial
membership provisioning before operational activation.

## Scoped commits from the host terminal

The execution environment cannot write `.git/index.lock`. Run these commands
from the repository root after the two qualification passes. They stage only
this milestone and preserve the owner's committed ignore changes.

```bash
(
  set -e
  test "$(git branch --show-current)" = feature/refactoring
  test "$(git rev-parse --short HEAD)" = a0871bc
  git diff --cached --quiet
  git add -- backend/apps/telemetry/{models.py,migrations/0004_historical_composite_keys.py} \
    backend/apps/telemetry/management/commands/{configure_timescale,verify_timescale_policies}.py \
    backend/apps/telemetry/services/{ingestion,bms_read}.py \
    backend/apps/business/services/{counters,utility_analytics}.py \
    backend/apps/metrics/{models.py,migrations/0002_alter_metric_semantic.py} \
    backend/apps/workspace/{services.py,templates.py,management/commands/configure_workspace.py} \
    backend/api/v1/{bms,licensing,reports,utility_analytics,urls,workspace}.py \
    backend/apps/reports/services/access.py backend/config/settings/base.py \
    backend/apps/licensing/entitlements.py \
    backend/tests/{test_bms_vertical_slice,test_primary_release,test_primary_analytics_and_license,test_timescale_hypertables,test_utility_periods}.py \
    pyproject.toml scripts/qualify_common_ums.sh docs/common-ums
  git diff --cached --check
  git diff --cached --stat
  git commit -m "feat(ums): prepare Timescale history and scoped utility analytics"
  git status --short
)
```

## Configuration and API contracts

- Publish a catalog JSON document with
  `python backend/manage.py configure_capabilities catalog.json --actor ADMIN_UUID`.
  A publication contains `modules` and `features` arrays of objects. Each
  object has `code` and `label`. Features include `module` and may include
  `permissions`. Both accept a `dependencies` array of codes.
- Set one tenant's selections with the same command and `--tenant TENANT_UUID`.
  In this mode both arrays contain codes. The platform-admin
  `PUT /api/v1/capabilities/tenants/<tenant UUID>/` uses the same payload.
- Import offline BACnet points with
  `python backend/manage.py import_bacnet_inventory points.json --actor ADMIN_UUID --tenant TENANT_UUID --controller CONTROLLER_UUID`.
  Each row has integer `object_type`, `object_instance`, `property_identifier`
  and string `name`. Existing point bindings survive imports.
- The gated `POST /api/v1/reports/runs/` accepts `definition_id`, `output_format`
  and `parameters`. Poll the requester-owned `GET /api/v1/reports/runs/<run UUID>/`
  for the report state and authorized artifact UUID.
  `GET /api/v1/reports/artifacts/<artifact UUID>/` streams an
  authorized local artifact and audits access. Both require tenant and
  organization headers and an organization-wide grant. Keep
  `REPORT_STORAGE_ROOT` private and shared by web and report workers.
  Legacy artifacts require a separate reviewed migration. S3 download
  remains pending.
- `python backend/manage.py license_installation` prints or establishes the
  stable vendor enrollment UUID. The import service accepts client-configured
  Ed25519 public keys, a canonical signed payload and the expected tenant.
  Use `license_exchange --sync` for vendor HTTPS activation or renewal. The
  installation sets `LICENSE_VENDOR_ENDPOINT`. The platform-only status route remains behind its qualification switch.

- Save a workspace draft or publish a new immutable organization revision with
  `python backend/manage.py configure_workspace workspace.json --actor ADMIN_UUID --organization ORGANIZATION_UUID`.
  Add `--publish` to publish. The document contains explicit navigation trees
  and dashboards with device and metric public UUIDs. See the validation
  contract in the workspace service. The primary routes and switches are listed in
  API_INVENTORY.
- The BMS history source `bms.device_history.v1` requires the report definition
  to declare `device`, `metric`, `start` and `end` parameters. Requests and
  downloads require organization-wide report and entitled telemetry permissions.
  Reports fail when the selected period yields more than 500 readings.

## Additional platform workflows

- Export a versioned offline activation or renewal request with
  `python backend/manage.py license_exchange --actor ADMIN_UUID --tenant TENANT_UUID --export`.
  Use `--import-response response.json` to install the vendor response, or
  `--status` to inspect local validity. Trust keys come from installation
  settings. The response supplies only version, payload and signature.
- Use `python backend/manage.py configure_environmental_workspace bindings.json --actor ADMIN_UUID --organization ORGANIZATION_UUID --device DEVICE_UUID`.
  Bind supported environmental roles to device-model metric UUIDs. Add
  `--publish` only to replace the currently published workspace definition
  with the generated environmental workspace. The default saves a draft.

- Use `configure_workspace utility.json --utility-template --actor ADMIN_UUID --organization ORGANIZATION_UUID`
  to render a draft utility dashboard. The JSON object has `label` and
  `measurements`, with `code`, `label`, `kind`, `device` and `metric` in each
  binding. Supported kinds are `consumption` and `peak_demand`. Use
  `--publish` to replace the currently published workspace definition.
