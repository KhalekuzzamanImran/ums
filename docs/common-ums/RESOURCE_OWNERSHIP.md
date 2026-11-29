# Resource ownership inventory

This inventory follows the current models. Tenant ownership generally derives
from Organization. Tenant UUIDs identify a security boundary, while tenant
membership grants eligibility and organization/site roles grant resource access.

| Application | Classification and ownership root |
| --- | --- |
| Users | User is a global identity. Django groups and permission definitions are platform global. |
| Tenancy | Tenant is the ownership root. TenantMembership belongs directly to Tenant and links one global User. |
| Organizations | Organization belongs directly to Tenant after mapping. OrganizationUnit and Site belong to Organization. Location belongs to Site. Role is organization-owned or a shared template with no Organization. OrganizationMembership assigns a role in a Tenant or Organization and may narrow organization grants to a business unit, site or location. |
| Catalog and protocols | Utility, Unit, Manufacturer, DeviceType, DeviceModel and ProtocolCapability are platform reference data. |
| Devices | Device and Gateway are site-owned, with redundant Organization links. Device may live at a Location. DeviceEndpoint derives ownership from Device. SnmpEndpointConfig, ModbusTcpEndpointConfig and MqttEndpointConfig derive ownership from DeviceEndpoint. |
| Credentials | CredentialProfile belongs to Organization. Endpoint and channel references must match that Organization. |
| Metrics | MetricGroup, Metric, DeviceModelMetric, SnmpMetricMapping, ModbusMetricMapping and MqttMetricMapping are shared definitions and templates. Customer-specific readings and assignments derive ownership from Device. |
| Configuration | CollectionProfile belongs to Organization. CollectionProfileMetric derives ownership from its profile. DeviceCollectionAssignment and CollectionConfigurationRevision derive ownership from Device. Validate profile and device ownership together. |
| Scheduler | CollectionSchedule and PollRun derive ownership from Device. PollRunMetric and PollRunAttempt derive ownership from PollRun. Verify referenced endpoints and revisions share the same device. |
| Telemetry | NumericTelemetry, StateTelemetry, LatestNumericTelemetry and LatestStateTelemetry derive ownership from Device. IngestionBatch derives from PollRun when present. Batches without a poll run need a verified ingestion owner before tenant exposure. |
| Business | UtilityContract belongs to Site and Organization. ContractMeter and TariffPlan derive from UtilityContract, and TariffRule from TariffPlan. EmissionFactor and DerivedMetric allow shared definitions as well as organization-owned records. ReferenceQuantity, FormulaVariableBinding, CalculationRun and DerivedMetricValue belong to Organization and may have a Site. ReferenceQuantityValue, DerivedMetricFormula and FormulaVariable derive from their parent definitions. |
| Alerts | AlertRule, AlertInstance and MaintenanceWindow belong to Organization and may reference narrower scopes. AlertOccurrence derives from AlertInstance and MaintenanceScope from MaintenanceWindow. TrapEvent can be unassigned and requires ownership validation before tenant exposure. |
| Notifications | NotificationChannel and NotificationPolicy belong to Organization. NotificationTemplate can be shared or organization-owned. NotificationPolicyChannel derives from its policy. NotificationDelivery derives from its alert, with channel ownership to validate. |
| Reports | ReportDefinition can be shared or organization-owned. ReportParameter derives from its definition. ReportSchedule and ReportRun belong to Organization. ReportArtifact derives from ReportRun. |
| Audit | AuditEvent belongs to Organization when present. Platform and tenant membership events may have no Organization. Membership events record the tenant UUID explicitly. |

## API and administration coverage

- Organization discovery requires tenant eligibility and an active organization
  grant. Organization-unit, site, location and device APIs use action-filtered
  grants and ownership filters. Location context selects an exact location.
  Descendant grant expansion is implemented and awaits PostgreSQL qualification.
- Catalog reads expose shared reference data to authenticated users. Identity
  and health routes are global. The Django admin is restricted to active
  platform superusers. Tenant delegation through admin is pending.
- Scheduler, collector input, ingestion, scheduled reports and notification
  channel checks use stored ownership. Artifact keys include the tenant UUID.
  Interactive reports, downloads, business and maintenance operations remain
  unqualified. Redis keys identified in application code are global health checks.
  Introduce tenant UUID scoping before adding tenant-data caches.

## PostgreSQL strategy

Use foreign keys, scoped uniqueness and write-path validation. For redundant
parent references, qualify composite foreign keys in isolated PostgreSQL after
a read-only mismatch inventory. Keep telemetry constraints compatible with
Timescale partition and indexing requirements. Existing authorization uses
application query scopes. RLS remains an open design decision that requires
pooled connection, migration and worker-context qualification.

Keep Organization ownership nullable until the explicit mapping is audited
against an isolated copy. Before adding NOT NULL, require zero unmapped rows
and control concurrent organization creation during validation and migration.
Then add tenant-scoped code uniqueness while reviewing callers that currently
assume global code uniqueness.

Equipment templates are platform-owned and use shared profiles. Utility systems
belong to the organization's site. Their optional location must belong to that
site. Each equipment asset binds a device to a system and matching template.
The detail API validates the tenant, device grant, feature entitlement, system
site, location context and device model. Exposed references contain no endpoint
credentials or controller addresses. Indexed history continues to belong to
the observation-time tenant and scope.
