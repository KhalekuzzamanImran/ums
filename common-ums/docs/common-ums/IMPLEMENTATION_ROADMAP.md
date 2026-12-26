# Implementation Roadmap

1. Identity and authentication; qualify the migration and auth on isolated PostgreSQL.
2. Explicit tenant lifecycle, organization/location hierarchy, and safe backfill.
3. Deny-by-default hierarchical authorization, object checks, tenant-owned relations,
   admin/background/cache/report scope, and negative tests.
4. Product module/feature registry and dependency validation.
5. Client-side signed license verification and entitlements; vendor issuer stays separate.
6. Dynamic navigation over controlled routes and effective entitlements.
7. Utility/equipment templates and protocol configuration, prioritizing Tarashima
   BACnet/BMS contracts.
8. Validated collection configuration, immutable publishing, and edge APIs.
9. Tenant-aware idempotent telemetry, atomic latest values, and bounded queries.
10. Safe dashboard composition and authorized widget data services.
11. Utility analytics/ESG provenance and aggregation semantics.
12. Correct alert/notification delivery, maintenance, and reporting workflows.
13. Scoped administrative onboarding and deployment, backup, and security hardening.
14. PostgreSQL/Timescale integration, security, performance, and recovery
    qualification against representative targets.

The frontend, vendor licensing server, and standalone edge runtime are separate
deliverables. A phase completes only after behavioral tests and applicable
migration and operational qualification.

The current acceptance ledger is in [Requirement Traceability](REQUIREMENT_TRACEABILITY.md).
The remaining functional work includes the dashboard template catalog,
report coverage, unified onboarding and both synthetic customer scenarios.
Distributed worker and release qualification follow the functional gates.


## Master phase execution protocol

Develop the existing modular Django backend as one of four independently
deployable applications. The other applications are the asynchronous
edge collector, frontend, and vendor-controlled licensing server.
Preserve previously qualified architecture and approved decisions.

Apply this protocol at the start of every subsequent phase prompt.

1. Read the relevant documents in this directory and inspect the actual
   implementation, migrations, tests, branch, commits, index, and working
   tree. Classify the requested requirements as complete, partial, missing,
   or blocked. Record the preceding qualification outcome and reconcile it
   with the actual commit or working tree before starting the next phase.
2. Reuse qualified architecture and deliver the requested functional
   scope. Keep configurations declarative and continue independent work
   when an unrelated decision is blocked. Evidence of working behavior is
   required for completion.
3. Enforce tenant isolation, hierarchical scope, action permissions,
   capability selection, signed license entitlements, credential
   confidentiality, historical observation ownership, input validation
   and auditing in services, APIs and background tasks. Protect private
   report artifacts with independent authorization.
4. Add meaningful unit, integration, API, migration, concurrency and
   negative authorization tests wherever the change calls for them.
   Run formatting, linting, dependency lock verification, framework checks,
   migration checks and applicable qualification.
5. Use the existing host qualification script. Target at least 85%
   meaningful statement coverage. Keep actual PostgreSQL and TimescaleDB
   evidence separate, with SQLite smoke tests recorded as local checks.
   Rerun a qualified TimescaleDB suite when relevant implementation,
   schema, dependencies or acceptance scope change. Correct failures
   without weakening tests, coverage measurement, authorization or
   constraints.
6. Update requirement traceability, API contracts, project state, task
   register and handoff. Record the exact verification results, applicable
   database and scope, remaining blockers and next executable action.
   Distinguish a tested working tree from a durable commit and an
   operational release.
7. Create a scoped feature-branch checkpoint after qualification.
   Preserve owner files and safe release defaults. When host execution or
   Git writes are blocked, provide one consolidated qualification command
   for any outstanding run and one reviewed scoped commit sequence.

Routine implementation, refactoring, migration generation, isolated
testing, documentation and scoped feature-branch commits are within the
phase authorization. Obtain explicit owner approval for operational
migrations, production deployment, live equipment communication, actual
customer mapping, destructive operations, major architecture changes,
commercial licensing decisions, merges and remote pushes. Respect host
and sandbox restrictions.
