# Common UMS handoff

The owner qualified and committed `57803cf` on `feature/refactoring` and
then passed BMS onboarding on actual TimescaleDB and 96 ordinary
PostgreSQL tests for the subsequent measurement-role and trends revision.
Milestone A's functional acceptance is satisfied and its durable checkpoint
awaits the first host commit below. The release switches remain off.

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

The owner already ran the database qualification needed for the first
commit. The execution environment has read-only Git metadata. From the
host repository root, stage the qualified router patch against the index
so the new Milestone B routes stay in the working tree.

```bash
(
  set -e
  test "$(git branch --show-current)" = feature/refactoring
  test "$(git rev-parse --short HEAD)" = 57803cf
  git diff --cached --quiet
  git apply --cached <<'QUALIFIED_ROUTER'
diff --git a/backend/api/v1/urls.py b/backend/api/v1/urls.py
index 6fc6e55..776f69c 100644
--- a/backend/api/v1/urls.py
+++ b/backend/api/v1/urls.py
@@ -7,6 +7,7 @@ from api.v1.catalog.views import (
     UtilityViewSet,
 )
 from api.v1.devices.views import DeviceViewSet
+from api.v1.equipment import EquipmentDetailView, EquipmentRolesView
 from api.v1.licensing import LicenseStatusView
 from api.v1.organizations.views import (
     LocationViewSet,
@@ -19,7 +20,9 @@ from api.v1.utility_analytics import (
     UtilityIntervalDemandView,
     UtilityPeakDemandView,
     UtilityPeriodView,
+    UtilityProductionTrendView,
     UtilityProductionView,
+    UtilityTrendView,
 )
 from django.urls import include, path
 from rest_framework.routers import DefaultRouter
@@ -74,5 +77,23 @@ urlpatterns = [
         UtilityProductionView.as_view(),
         name="utility-production",
     ),
+    path(
+        "equipment/assets/<uuid:asset_id>/", EquipmentDetailView.as_view(), name="equipment-detail"
+    ),
+    path(
+        "equipment/assets/<uuid:asset_id>/roles/",
+        EquipmentRolesView.as_view(),
+        name="equipment-roles",
+    ),
+    path(
+        "analytics/devices/<uuid:device_id>/consumption-trend/",
+        UtilityTrendView.as_view(),
+        name="utility-consumption-trend",
+    ),
+    path(
+        "analytics/devices/<uuid:device_id>/production-trend/",
+        UtilityProductionTrendView.as_view(),
+        name="utility-production-trend",
+    ),
     path("", include(router.urls)),
 ]
QUALIFIED_ROUTER
  git add -- backend/api/v1/{equipment,utility_analytics}.py backend/config/settings/base.py \
    backend/apps/business/services/utility_analytics.py \
    backend/apps/configuration/{admin,models,measurement_roles}.py \
    backend/apps/configuration/management/commands/configure_equipment.py \
    backend/apps/configuration/migrations/{0003_equipmenttemplate_utilitysystem_equipmentasset_and_more,0004_equipmenttemplate_measurement_roles_and_more}.py \
    backend/apps/configuration/services/equipment.py \
    backend/apps/devices/bacnet_setup.py backend/apps/devices/management/commands/configure_bacnet.py \
    backend/apps/edge/management/{__init__.py,commands/__init__.py,commands/configure_edge.py} \
    backend/tests/{test_utility_periods,test_primary_analytics_and_license,test_bms_vertical_slice,test_equipment_configuration}.py \
    scripts/qualify_common_ums.sh \
    docs/common-ums/{API_INVENTORY,EDGE_INTEGRATION_CONTRACT,FRONTEND_INTEGRATION_CONTRACT,HANDOFF,LICENSING_ARCHITECTURE,PROJECT_STATE,REQUIREMENT_TRACEABILITY,RESOURCE_OWNERSHIP,ROLLOUT,TASK_REGISTER,TEST_STRATEGY}.md \
    docs/common-ums/openapi/{v1-57803cf,v1-bms-onboarding-qualified,v1-roles-trends-qualified}.yaml
  git diff --cached --check
  git diff --cached --stat
  git commit -m "feat(ums): checkpoint qualified BMS onboarding and equipment trends"
  git log -1 --oneline
)
```

The next block qualifies and commits the independent commissioning and
equipment analytics changes. It expects 104 ordinary tests. The previous
TimescaleDB evidence covers the unchanged history, BMS and edge paths.

```bash
(
  set -e
  test "$(git branch --show-current)" = feature/refactoring
  test "$(git log -1 --format=%s)" = "feat(ums): checkpoint qualified BMS onboarding and equipment trends"
  git diff --cached --quiet
  bash scripts/qualify_common_ums.sh postgres
  git add -- backend/api/v1/{urls,equipment_analytics}.py \
    backend/apps/business/services/equipment_analytics.py \
    backend/apps/configuration/services/{equipment_catalog,resolver}.py \
    backend/apps/configuration/management/commands/configure_equipment_catalog.py \
    backend/apps/devices/protocol_setup.py backend/apps/devices/management/commands/configure_protocol.py \
    backend/apps/workspace/{services,templates}.py \
    backend/apps/workspace/management/commands/configure_workspace.py \
    backend/tests/{test_milestone_b_commissioning,test_equipment_analytics_and_dashboard}.py \
    docs/common-ums/MILESTONE_B_COMMISSIONING.md \
    docs/common-ums/openapi/v1-equipment-analytics-candidate.yaml
  git diff --cached --check
  git diff --cached --stat
  git commit -m "feat(ums): stage protocols and serve equipment role analytics"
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
