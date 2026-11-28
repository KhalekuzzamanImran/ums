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
