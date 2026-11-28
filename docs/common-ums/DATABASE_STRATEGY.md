# Database Strategy

PostgreSQL 17/TimescaleDB remains the relational and historical telemetry store;
Redis remains broker/cache. Preserve existing data and migration history.

Migrations must be reviewed and qualified on isolated PostgreSQL/TimescaleDB.
Verify the target database before writes. Never reset/drop operational databases
or run database-writing tests against them. Identity migration checks lower-trimmed
email collisions and aborts without deleting or merging accounts. It is generated
and its constraint, conflict preflight, and concurrent creation tests passed in
the owner’s isolated environment. Operational application remains pending.

Tenant ownership should be explicit and indexed. Plan backfill/conflict reports
before non-null constraints. Prefer database constraints for cross-tenant
relationships where practical. Consider RLS only after testing request/worker
context with connection pooling.

The approved root is an independent `Tenant`, above business `Organization`.
Current schema adds Tenant and a nullable Organization foreign key. No data
backfill was generated: mapping existing organizations is
ambiguous without an explicit owner-provided mapping. Keep the FK nullable until
inventory, mapping validation, and integration tests support a later enforcement
migration. Tenant and Organization schema migrations are generated but not
applied operationally. TenantMembership is additive and depends on the identity
migration. The prior tenancy batch passed. Organization migration 0004 adds scoped role
assignments and awaits isolated qualification.

Numeric/state hypertables use `(observed_at, event_key)` uniqueness; latest values
use device/metric uniqueness. Current ingestion ignores bulk insert counts and
latest updates are not timestamp-conditional atomic upserts. Qualify hypertable
constraints, indexing, compression/columnstore, and retention before changing
schema or policies.

Design target (not measured): 500 devices × 80 metrics / 30s = 40,000 points per
sweep, about 1,333/s and 115.2M/day; edge buffer target 72 hours. Benchmark before
capacity claims or storage changes.

## Historical hypertable conversion gate

The disposable PostgreSQL suite currently uses ordinary telemetry tables.
The historical tables declare an id-only primary key, while TimescaleDB
requires every unique index, including a primary key, to contain the
partition column `observed_at`. The event identity constraint already uses
that column. Design and test an incremental key change on existing data
before running `configure_timescale`. Verify conversion, provenance upgrade,
duplicate events, time-range access, and retention and compression
compatibility on disposable hypertables. Operational policies stay unchanged.
