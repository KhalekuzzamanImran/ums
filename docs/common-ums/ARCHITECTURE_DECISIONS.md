# Architecture Decisions

## ADR-001: Retain the Django modular monolith

Keep the repository and app boundaries where they meet domain needs. Existing
identity, organization, inventory, collectors, telemetry, business, operations,
reports, and infrastructure are reusable. Do not replace the project or split
prematurely into microservices.

## ADR-002: Canonical email with username compatibility

Retain custom `AbstractUser`, email `USERNAME_FIELD`, and username column. Trim
and lowercase the full email for identity and mirror it to username. Retain
Django's field-level unique requirement and add database `LOWER(TRIM(email))`
uniqueness. A migration preflights conflicts and fails without merging/deleting
accounts. Implemented in the current worktree; PostgreSQL qualification pending.

## ADR-003: Configuration, not client branches

Stable capability codes are platform-owned. Customer labels, hierarchy, modules,
menus, dashboards, and assignments are data validated against those capabilities.

## ADR-004: Vendor licensing authority is external

This backend only verifies imported signed licenses and resolves local
entitlements. It never stores vendor private keys or issues production licenses.

## ADR-005: Preserve TimescaleDB pending measurement

Retain current PostgreSQL/Timescale tables and policies until isolated schema,
load, retention, and storage benchmarks justify a change.

## ADR-006: Independent tenant boundary above organizations

**Status: Approved by the owner on 2026-11-28.** Introduce a separate Tenant
entity as the application data-ownership and administration boundary. Existing
Organization records remain business entities within a tenant and are not
themselves tenant boundaries. One tenant may own multiple organizations.

Commercial Customer, Installation, License, Tenant, Organization, Site,
Location, User, TenantMembership, and RoleAssignment are distinct concepts.
The future vendor licensing authority owns customer registration and license
issuance; this backend must not hold vendor private signing keys. The initial
schema keeps `Organization.tenant` nullable until an explicit mapping is
reviewed and backfilled. It must not infer one tenant per organization or place
all existing organizations into one tenant. Only after data inventory and
mapping may a later migration require ownership.

The tenancy app owns Tenant lifecycle and tenant eligibility. OrganizationMembership
continues to represent organization/site role grants. The current API scope and
remaining qualification are documented in ADR-007.

## Open owner decisions

License grace/expiry continuity durations; explicit mapping of current
organizations to tenants after inventory; and whether RLS fits the selected
pool and worker context.

## ADR-007 — Tenant eligibility and resource grants

The owner-qualified PostgreSQL identity tests satisfy the implementation gate
for TenantMembership. An active membership in the explicitly selected active
Tenant is required for protected domain APIs. Scope derives from verified
organization, site and optional exact location headers. Organization/site
role grants are filtered per action and constrain the object query and write
target. Active superusers use the platform admin and audited management
commands for cross-tenant operations. Resource API requests still require
explicit memberships and grants. See RESOURCE_OWNERSHIP for residual scope
gaps and the PostgreSQL isolation strategy.

## ADR-008 — Action-specific scope inheritance

OrganizationMembership is the role assignment model. Active grants combine by
union for each action. Tenant grants use active platform role templates and
cover organizations in that tenant. Organization grants cover that organization.
Organization-unit grants follow business descendants into their sites.
Site grants cover that site's locations and devices. Location grants follow
physical descendants in the same site. They do not confer access to the site
or to parent or sibling locations. Explicit site and exact location selection
intersect the resulting scope. TenantMembership still establishes eligibility.
Resource writes check both the selected resource and submitted relation targets.
Interactive and admin reparenting are blocked until an audited move workflow
can review authorization impact. Database shape constraints protect assignment
structure. Cross-table integrity and runtime qualification remain open.

## ADR-009 — Worker authority and ownership

Celery producers and worker broker credentials are trusted system identities.
Tenant UUIDs in messages select scope and do not authenticate the producer.
Workers compare the UUID, protocol, and redundant relationship chain against
stored resources before polling or ingesting. Scheduled report generation and
notification dispatch use validated ownership instead of interactive membership.
MQTT and trap callers must supply an already authenticated endpoint assignment.
Broker ACLs, machine authentication, interactive jobs, artifact downloads and
the remaining tenant-owned services require further qualification.

## ADR-010 — Qualification boundary for catalog, reporting and BMS

The platform catalog publishes an atomic dependency-validated configuration.
Tenant selection stores enabled codes separately from vendor entitlements and
action grants. Report requests and local artifact downloads require
organization-wide grants. Manual execution rechecks the requesting user's
grant. Report parameters are validated scalars and approved handlers remain
responsible for scoping their data queries. The candidate HTTP routes remain
unmounted. BACnet controller and point inventory reuse tenant-owned devices
and global metric definitions. Offline inventory never contacts equipment.

## ADR-011 — BACnet edge candidate and commercial admission

A collector is bound to one active site. Version 1 publishes one read-only
BACnet controller and one point per device metric. One active assignment per
controller is enforced in PostgreSQL. BACnet-only assignments are separate
from the working legacy polling protocols. Edge credentials are random
32-byte secrets. Only a digest is stored, and the machine scheme is distinct
from user JWT authentication. Credentials and assignments can be revoked.

A valid local license, enabled dependencies and capacity are required for
new registration and publication. Runtime collector authentication continues
to enforce current tenant and assignment ownership. It has no dependency on
vendor network calls or license expiry, pending a reviewed continuity policy.
User telemetry reads require current license, tenant configuration and action
scope. Effective access is computed without a shared authorization cache.

## ADR-012 — Observation ownership and workspace publication

BMS reads require immutable organization, site and location UUIDs recorded
from the locked device at ingestion. They also require current access to
that same device scope. An unknown legacy provenance is excluded. Reassignment
does not backfill or reinterpret observations. Pending an audited transfer
workflow, a published controller cannot be republished under a different
site or location.

Workspace definitions are declarative organization revisions. The latest
published revision supplies navigation and widget metadata. Every route key
comes from a controlled registry. Grant and entitlement checks filter
navigation, while each widget independently reuses the protected telemetry
read. Drafts, route choices and presentation configuration confer no data access.

## ADR-013 — Tenant provenance and revision boundary

Persist tenant, organization, site and location UUIDs on accepted observations.
Scoped reads require them to match the authorized current scope. Edge revisions
pin the assignment and device scope. The revision interval starts at
acknowledgment and ends at the next acknowledgment. A still-authorized collector
can submit a buffered observation in that interval for its continuously active
assignment within the 72-hour window. The database rechecks scope under the device
lock. Unverifiable batches are rejected atomically. Identical committed
retries retain the stored receipt until the machine credential is revoked.
Historical backfills require independently verified history and approval.

## ADR-014 — Historical composite primary keys

Numeric and state history retain their database-generated IDs and time-qualified
event constraints. Their ORM primary keys include observed time and ID to
match TimescaleDB partitioning. Latest rows, ingestion batches and edge receipts
remain relational. Database and Django state advance in the same migration.
See DATABASE_STRATEGY for conversion and rollback boundaries.

## Multi-controller edge candidate

The backend publishes independent immutable BACnet assignment revisions. The
collector acknowledges the revision checksum before ingesting any observation for
that revision. An aggregate receipt commits with the telemetry from all groups.
PostgreSQL serializes publication and writes for the same collector. Redis reserves
request, volume and concurrency capacity atomically before opening the ingestion
transaction. Existing single-controller clients retain the v1 representation.
The v2 HTTP routes require a separate default-off switch. See
EDGE_INTEGRATION_CONTRACT for replay authorization and acceptance status.
