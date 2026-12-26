# Target Architecture

Keep the existing Django modular monolith and app boundaries where they fit.
Django owns identity, administration, APIs, configuration, authorization,
audit, and business workflows. PostgreSQL/TimescaleDB remains the data platform;
Redis remains broker/cache. Existing Celery collection workers remain until a
separate edge runtime is verified and collection ownership is transitioned.

| Domain | Existing implementation | Target disposition |
| --- | --- | --- |
| Identity | `apps/users`, JWT | Refactor, retain custom `AbstractUser` and table |
| Tenancy | New `apps/tenancy`; nullable ownership on `apps/organizations.Organization` | Tenant is an independent application data/admin boundary; organizations remain tenant-owned business entities. Additive mapping and membership integration are pending. |
| Organization hierarchy | `apps/organizations` | Retain organization, organization unit, site, location, roles, and memberships; keep business and physical hierarchies distinct |
| Catalog/inventory | `catalog`, `protocols`, `devices`, `credentials`, `metrics` | Reuse and extend with templates and validations |
| Collection | `configuration`, `scheduler`, `collectors` | Reuse legacy runtime; add edge APIs and immutable publishing |
| Telemetry | `apps/telemetry` | Refactor correctness, scope, ingestion, queries |
| Business/operations | `business`, `alerts`, `notifications`, `reports`, `audit` | Reuse and complete verified behavior |
| Licensing, feature registry, navigation, dashboards | None found | New bounded domains and registries |

Human resource requests resolve explicit tenant context and fail closed.
Roles scope tenant, organization, business-unit, site and nested-location
actions on existing APIs. Workers validate tenant and resource context at
collection, ingestion and scheduled report boundaries. See ADR-008 and ADR-009
for inheritance, trust boundaries and qualification gaps. Edge agents authenticate as installations,
fetch versioned configuration, acknowledge revisions, heartbeat, and submit
idempotent batches. Licensing server is vendor-operated and external; clients
verify signed licenses with public keys only.

Route, widget, protocol, report-handler, and feature registries are code-owned;
tenant configuration selects supported capabilities and cannot add executable
behavior. Avoid premature microservices and retain current deployment topology
unless a verified requirement justifies a change.
