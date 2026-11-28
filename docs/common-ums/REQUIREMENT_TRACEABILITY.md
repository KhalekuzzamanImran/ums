# Requirement Traceability

Status means source-verified implementation, not a claim of production
qualification.

| Requirement | Evidence | Status / gap |
| --- | --- | --- |
| Identity | Manager, admin and PostgreSQL uniqueness/preflight/concurrency tests | Three PostgreSQL cases host-qualified. Historical upgrade, reversal and full authentication qualification remain |
| Tenant hierarchy | Tenant, TenantMembership, nullable Organization ownership, explicit mapping command | Prior schema and site tests host-qualified. Migration 0004 host-qualified. Operational mapping remains pending |
| Hierarchical authorization | Tenant context and action-filtered tenant, organization, business-unit, site and nested-location grants | Extended grants and worker guards implemented. Database integrity, interactive job authorization and PostgreSQL qualification remain |
| Module/feature registry | Persistent catalog and tenant configuration with dependency and cycle checks | Platform-only tenant configuration mounted. Broader endpoints remain candidates |
| Vendor-signed license client | Ed25519 verifier, stable installation ID, and replay-guarded import | Offline enrollment and renewal export/import with local status. HTTPS activation/renewal transport is mock-tested. Status API, revocation and continuity policy remain |
| Dynamic navigation/dashboard | Workspace revisions, entitlement-filtered navigation, and independently authorized device widgets | Primary read routes wired with default-off switches. Mounted PostgreSQL, version-history APIs and wider widget types remain |
| Utility/equipment and protocols | Catalog/devices/metrics; SNMP, Modbus TCP, MQTT | Partial; BACnet controller and offline point inventory implemented. Asset templates and live BACnet collection remain |
| Edge contract | Collection profiles/revisions and poll runtime | Partial; BACnet edge identity, configuration, heartbeat and batch candidate APIs implemented. Prior candidate flow PostgreSQL-qualified. Mounted replay contract and deployment controls remain |
| Telemetry | Numeric/state tables, latest tables, ingestion/query services | Partial; persisted counts and serialized latest updates implemented. Candidate edge ingestion and bounded read APIs implemented. Owner qualified tenant/site/location provenance. Assignment-pinned offline replay implemented. Mounted PostgreSQL, hypertable conversion and load qualification remain |
| Analytics/ESG | Tariffs, formulas, factors and calculations | Partial; bounded cumulative counter service uses authorized provenance. Unit catalog, broader analytics and ESG qualification remain |
| Alerts/notifications | Rule lifecycle and provider-confirmed delivery boundary; false SENT removed | Partial; no concrete provider, retry, or stale recovery |
| Maintenance | Maintenance windows | Partial; work orders and history absent |
| Reporting | Exporters, report models, storage, tasks | Partial; no built-in data handlers verified; scheduled ownership checks and tenant-prefixed storage implemented. Interactive jobs and local downloads implemented for qualification. Device history source and local scoped downloads implemented. BMS candidate flow owner-qualified. Primary report routes gated. Mounted PostgreSQL, S3 and broader report sources remain |
| Audit/admin | Audit middleware/writer and app admins | Partial; tenant scope and onboarding workflow need review |
| Deployment | Docker, Compose, CI, runbooks | Partial; bootstrap generates and applies migrations automatically |
