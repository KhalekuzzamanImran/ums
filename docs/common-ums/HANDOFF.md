# Common UMS handoff

Milestone A closed at the owner's combined commit `4642582` on
`feature/refactoring`. The same commit passed 104 ordinary PostgreSQL tests
and three subtests at 81% coverage. The earlier successful TimescaleDB
qualification remains the storage evidence for BMS. See
[qualification evidence](TEST_STRATEGY.md). The 112-case PostgreSQL run
qualified the subsequent protocol and rollup working tree. The latest
durable qualified commit remains `4642582`. Apply the
[master phase execution protocol](IMPLEMENTATION_ROADMAP.md) to subsequent
phase prompts.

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

## Host commit for the qualified working tree

The protocol and rollup working tree passed the owner’s 112-case ordinary
PostgreSQL run. Git metadata is read-only in the execution environment.
Run the scoped commit from the host repository root. A new qualification
run is required if runtime source, migrations or tests have changed since
the owner’s run.

```bash
(
  set -e
  test "$(git branch --show-current)" = feature/refactoring
  test "$(git rev-parse --short HEAD)" = 4642582
  git diff --cached --quiet
  git add -- backend/api/v1/{catalog/serializers,catalog/views,urls,utility_rollups}.py \
    backend/apps/alerts/{models.py,migrations/0003_trapevent_receiver_event_digest_and_more.py} \
    backend/apps/business/{models.py,migrations/0004_utilityrolluprevision.py,services/utility_rollups.py} \
    backend/apps/business/management/{__init__.py,commands/__init__.py,commands/configure_utility_rollup.py} \
    backend/apps/devices/{models,protocol_setup}.py \
    backend/apps/devices/migrations/{0004_alter_deviceendpoint_protocol_and_more,0005_mqttendpointconfig_delivery,0006_snmptrapendpointconfig_alter_deviceendpoint_protocol}.py \
    backend/apps/protocols/{models.py,migrations/0003_alter_protocolcapability_protocol.py,migrations/0004_alter_protocolcapability_protocol.py} \
    backend/apps/tenancy/worker_scope.py backend/collectors/mqtt/consumer.py \
    backend/collectors/trap_receiver/{commissioned,processor}.py \
    backend/tests/{test_protocol_extensions,test_utility_rollups}.py \
    docs/common-ums/{API_INVENTORY,FRONTEND_INTEGRATION_CONTRACT,HANDOFF,IMPLEMENTATION_ROADMAP,MILESTONE_B_COMMISSIONING,PROJECT_STATE,PROTOCOL_AND_ROLLUP_CANDIDATE,REQUIREMENT_TRACEABILITY,TASK_REGISTER,TEST_STRATEGY}.md \
    docs/common-ums/openapi/v1.1.0-rc.1-rollups.yaml
  git diff --cached --check
  git diff --cached --stat
  git commit -m "feat(ums): commission RTU and event protocols and publish utility rollups"
  git log -1 --oneline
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

- Use `configure_bacnet controller.json --actor ADMIN_UUID --tenant TENANT_UUID --device DEVICE_UUID`
  and add `--apply` after review. The manifest contains controller settings and
  BACnet point identifiers with names and device-model metric UUIDs.
- Use `configure_equipment asset.json --actor ADMIN_UUID --tenant TENANT_UUID`
  and add `--apply` to link the referenced device and reusable template to
  a utility system in its site. The manifest includes `device`, `template`
  and a `system` object with `code`, `name`, `utility` and nullable `location`.
  Create the template, shared profile, device and location through platform
  administration first. A newly staged collection assignment is inactive.

- Templates can declare `measurement_roles`, keyed by role code with
  `required`, `semantic` and `unit`. Use null for state units. An equipment
  manifest can supply a `measurements` object keyed by those roles. Each
  binding uses the public UUIDs `device` and `metric`. Devices share the
  equipment's site and its explicit system location when set. Existing
  bindings and role definitions need reviewed replacements when they change.
