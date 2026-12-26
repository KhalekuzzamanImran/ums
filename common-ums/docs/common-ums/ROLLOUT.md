# Operational rollout prerequisites

This plan requires a separate deployment authorization.

1. Verify an isolated backup restore, including PostgreSQL, Timescale
   extensions, hypertables, report artifacts, and the installation identity.
   Record backup time and a recoverable rollback point.
2. Run migration consistency and lock-duration checks on a fresh database
   and a restored production-like database. Examine additive telemetry
   provenance migrations against real hypertables before approval.
   Existing legacy rows remain unclassified and inaccessible to ordinary
   scoped reads until source ownership is independently established.
3. Inventory organizations and preview a reviewed mapping. Confirm tenant
   membership, role scopes, and context-header support in client applications.
   Establish the installation identifier, trust public keys out of band,
   and enroll license entitlements before assigning devices.
4. Inventory legacy Celery queues and drain or explicitly transition pending
   messages before worker argument changes. Verify edge assignments are
   distinct from active legacy collection. Validate reconnect, delayed
   observation rejection, credential rotation and idempotent retries.
5. Verify private artifact storage is shared by report workers and web
   instances and is outside public static paths. Keep legacy artifacts
   separately locked down until ownership and migration have been reviewed.
6. Deploy through an approved production application server with TLS,
   request limits, secrets supplied through protected configuration, and
   health/readiness checks. Verify database and Redis access, worker queues,
   lease recovery, storage health, latency and error observations.
7. Enable only qualified routes and validate scoped smoke scenarios. Abort
   on unexpected authorization errors, inconsistent migration inventory,
   orphaned edge assignments, or unhealthy services. Roll back app and
   worker binaries only when their schema and task contracts are compatible.
   Escalate any database restore or data rollback for separate approval.

The owner qualified the primary-router workflow on actual hypertables at
`57803cf`. Use the
route-specific enablement in API_INVENTORY only after the corresponding
deployment controls pass. Inventory existing edge revisions before
republishing because older revisions lack assignment and scope pins. Plan how
to drain or retain old queued observations for review. Use the trusted proxy
configuration to identify TLS and client IPs. Continue qualifying TimescaleDB
conversion independently from ordinary PostgreSQL.

For a Timescale rollout, verify backup and restore into an isolated copy,
apply telemetry.0004, then run the conversion preflight and inspect both
partitioning and job schedules. Measure the maintenance window with actual
data volume. Reverse the migration only before conversion. Rehearse the
restore path for a failed post-conversion rollout.

The configuration-driven onboarding acceptance has passed. Commit the
qualified milestone before operational release review. Use the proposed BMS switch
configuration in API_INVENTORY only after mapping, license continuity,
credential delivery, storage, ingress, and recovery prerequisites have
been reviewed. Code qualification does not authorize production conversion.
