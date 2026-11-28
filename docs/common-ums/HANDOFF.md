# Common UMS handoff

Continue on `feature/refactoring` at `0b178d9`. The owner passed all 83
tests and three subtests against isolated PostgreSQL in 87.24 seconds at
77% combined statement coverage. The primary router now wires edge,
telemetry, workspace, and reports. Each group defaults off pending
route-specific PostgreSQL qualification. Run the expanded batch in
TEST_STRATEGY with its test-level release settings.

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

The session cannot create `.git/index.lock`. From the repository root,
inspect `git status --short` and `git diff --cached` first. These commands
assume an empty index and the current branch. The first commit preserves the
owner-qualified identity checkpoint. Commit the remaining source and
documentation after running the expanded qualification.
The owner's local `.gitignore` edit remains outside these commits.

```bash
(
  set -e
  test "$(git branch --show-current)" = feature/refactoring
  git diff --cached --quiet
  git add -- backend/apps/users/models.py backend/apps/users/admin.py backend/apps/users/managers.py \
    backend/apps/users/migrations/0002_common_user_manager_and_normalized_email_constraint.py \
    backend/tests/test_user_admin.py backend/tests/test_user_identity.py \
    backend/tests/test_identity_postgres.py infrastructure/docker/compose.qualification.yml pyproject.toml
  git commit -m "refactor(identity): normalize email and qualify identity constraints"

  git add -- backend/api/tenant.py backend/api/organization_scope.py backend/api/permissions.py \
    backend/api/bounded_json.py backend/api/release.py \
    backend/api/ordering.py backend/api/v1/auth/views.py backend/api/v1/devices/{views,serializers}.py \
    backend/api/v1/organizations/{views,serializers}.py backend/config/admin.py backend/config/settings/base.py \
    backend/apps/organizations/{models.py,admin.py,services/access.py} \
    backend/apps/organizations/migrations/{0003_organization_tenant,0004_organizationmembership_location_and_more}.py \
    backend/apps/tenancy backend/apps/notifications/{tasks.py,services} \
    backend/apps/capabilities backend/apps/licensing backend/apps/edge backend/apps/workspace \
    backend/api/v1/urls.py backend/api/v1/platform_configuration.py backend/api/v1/workspace.py \
    backend/tests/test_workspace.py backend/tests/test_delivery_extensions.py \
    backend/tests/test_primary_release.py backend/tests/test_license_transport.py \
    backend/tests/test_edge_capacity_postgres.py backend/apps/business/services/counters.py \
    backend/api/v1/{reports,bms}.py backend/tests/test_bms_vertical_slice.py \
    backend/apps/devices/{admin.py,models.py,inventory.py,management} \
    backend/apps/devices/migrations/0003_alter_deviceendpoint_protocol_bacnetcontroller_and_more.py \
    backend/apps/protocols/models.py backend/apps/protocols/migrations/0002_alter_protocolcapability_protocol.py \
    backend/apps/reports/services/{access,interactive}.py \
    backend/tests/test_capability_registry.py backend/tests/test_delivery_configuration.py \
    backend/apps/reports/{tasks.py,services/core.py} backend/apps/scheduler/{tasks.py,services/runtime.py} \
    backend/apps/telemetry/services/{ingestion,bms_read}.py backend/apps/telemetry/models.py \
    backend/apps/telemetry/migrations/0002_latestnumerictelemetry_observed_location_id_and_more.py \
    backend/apps/telemetry/migrations/0003_latestnumerictelemetry_observed_tenant_id_and_more.py \
    backend/apps/reports/services/bms.py backend/collectors/common/execution.py \
    backend/collectors/{snmp,modbus}/{tasks,adapter}.py backend/collectors/mqtt/consumer.py \
    backend/collectors/trap_receiver/processor.py \
    backend/tests/test_{notification_delivery,organization_access,permissions,tenancy_models,tenancy_migration,tenant_scope,worker_tenant_scope}.py
  git commit -m "feat(ums): add scoped workers, capability administration and BMS configuration"

  git add -- README.md docs/common-ums
  git commit -m "docs(architecture): record qualification and scoped rollout"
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
  and `parameters`. `GET /api/v1/reports/artifacts/<artifact UUID>/` streams an
  authorized local artifact and audits access. Both require tenant and
  organization headers and an organization-wide grant. Keep
  `REPORT_STORAGE_ROOT` private and shared by web and report workers.
  Legacy artifacts require a separate reviewed migration. S3 download
  remains pending.
- `python backend/manage.py license_installation` prints or establishes the
  stable vendor enrollment UUID. The import service accepts client-configured
  Ed25519 public keys, a canonical signed payload and the expected tenant.
  Use `license_exchange --sync` for vendor HTTPS activation or renewal. The
  installation sets `LICENSE_VENDOR_ENDPOINT`. The status API remains pending.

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
