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

Historical numeric and state observations retain `(observed_at, event_key)`
uniqueness. Ingestion counts rows persisted for each batch and advances latest
values only for newer observations. Latest tables and edge receipts use
ordinary relational keys.

Design target (not measured): 500 devices × 80 metrics / 30s = 40,000 points per
sweep, about 1,333/s and 115.2M/day; edge buffer target 72 hours. Benchmark before
capacity claims or storage changes.

## Historical hypertable migration

`telemetry.0004` changes the two historical primary keys to
`(observed_at, id)`. It preserves existing IDs, identity sequences,
event-identity constraints, measurements and provenance. The historical
models have no incoming model FKs or admin registration and expose no row
PK in API responses. Django now represents historical `pk` as a tuple.
Database DDL and ORM state advance together through
`SeparateDatabaseAndState`. Extra inbound FK dependencies cause the key
change to fail without cascading. A new unique index is also checked at
conversion time, including the difference between key and included columns.

Using the two existing historical tables avoids copying observations to a
second persistence store. A separate global event registry would add writes
and change retention semantics. The existing time-qualified event key already
defines uniqueness, and ordinary edge receipts retain batch idempotency.

Run `configure_timescale --check` after migrating a restored copy to inspect
unique indexes without converting or changing policies. Conversion uses an
exclusive lock on both historical tables and the existing 7-day compression
and 180-day retention settings. Before any operational rollout, rehearse a
backup and restore with the pinned extension, inventory dependencies and
historical values, and measure the lock and conversion durations. Reversal
to the old key is supported on ordinary tables. The migration checks the
TimescaleDB catalog and refuses reversal after conversion. Use the reviewed
restore or forward-fix plan. The historical ID sequences remain database
generated. Direct inserts that override historical IDs across timestamps
are outside the supported ingestion contract.
The isolated two-pass qualification is described in TEST_STRATEGY.
