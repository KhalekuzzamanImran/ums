# Test strategy

The owner verified the isolated target and healthy container. The PostgreSQL
subset passed 10 tests with 42 deselected and 3 warnings in 32.23 seconds. The
complete coverage run passed 52 tests and 3 subtests with 1 warning in 42.78
seconds. Statement coverage was 74% (2,715 measured, 700 missed). Lock, Ruff
lint and format (185 files), Django checks, migration autodetection and diff
checks passed. The qualified PostgreSQL cases were:

- `test_membership_constraints_and_multiple_tenants`
- `test_membership_activation_is_audited_and_suspended_tenant_is_denied`
- `test_mapping_requires_complete_input_and_preserves_records`
- `test_tenant_context_requires_current_membership_and_mapped_organization`
- `test_action_grants_filter_reads_and_writes_by_site`
- `test_hierarchy_cycle_is_rejected`
- `test_database_constraint_rejects_case_and_space_variant_email`
- `test_migration_preflight_reports_conflicts_without_deleting_accounts`
- `test_concurrent_normalized_identity_creation_has_one_winner`
- `test_tenancy_upgrade_preserves_existing_identity_and_organization`

Location pagination lacked ordering. The ordering filter now applies a unique
primary key tie-breaker after scoping and filtering. The two psycopg warnings
are consistent with the two concurrency workers leaving healthy connections
open under Django's 60-second connection reuse setting. The migration test
uses the Django-managed connection and can surface those warnings during
garbage collection. Workers now close their own connections unconditionally.
The batch promotes paginator, resource and unraisable warnings to errors.
The latest 73-test owner run confirmed both warning fixes.

## Latest owner-qualified run

The prior 64-test run failed at teardown when a BACnet foreign key referred to
a table outside Django's flush set. BACnet classes now load from
apps.devices.models at startup. The migration test asserts both BACnet tables
are in Django's introspected flush set after migration restoration.

The owner reran the isolated PostgreSQL/TimescaleDB suite against the healthy
loopback qualification service. All **73 tests and three subtests passed in
61.28 seconds**, including 20 PostgreSQL cases. Combined statement coverage
was **74%** (3,653 measured, 936 missed). The run reported no test, teardown,
or targeted warning failures with warning-as-error flags.

The next owner run qualified edge.0001 and the two candidate router cases.
The warning-as-error run passed **75 tests, including 22 PostgreSQL cases,
and three subtests in 70.93 seconds**. Combined statement coverage was
**77%** (4,053 statements, 916 missed). There were no reported test, teardown,
or targeted warning failures. This result covers the candidate URLconf used
by the two router cases, not deployment on the application's primary router.

The subsequent owner run exercised workspace.0001, telemetry.0002 and the
primary capability endpoint. It reported **78 passed, one failed, and three
subtests passed in 81.46 seconds**, with **78%** combined coverage (4,379
statements, 985 missed). No migration teardown or targeted warning failures
were reported. The failing BMS case completed its authorized streaming
download. Its next request raised psycopg's closed-connection error.

Django's test client closes the exhausted streaming response while
request-finished database cleanup is disconnected. The test called
`response.close()` a second time after Django reconnected cleanup. This closed
the live PostgreSQL session inside pytest's rollback transaction. The test now
asserts that consuming the stream closed the response and retains the following
403 check. A clean PostgreSQL rerun is required.

The owner then passed **83 tests and three subtests in 87.24 seconds**, including
24 PostgreSQL cases. Combined statement coverage was **77%** (4,598 statements,
1,070 missed). There were no reported teardown errors or targeted warnings.
This run verified streaming response cleanup, the subsequent 403, tenant
provenance migration telemetry.0003, and concurrent collector capacity. The
expanded BMS scenario still ran against the previous qualification URLconf.

The owner then ran the primary-router suite and passed **85 tests and three
subtests in 90.54 seconds**, with **78% combined statement coverage**
(4,742 measured, 1,059 missed). No teardown failures or targeted warnings
were reported. The passing cases covered the mounted BMS and report workflows,
default-off switches, request limits, OpenAPI, credential rotation and
revocation, buffered replay and mocked vendor transport. This run used
ordinary history tables and did not qualify actual hypertables.

The next host batch selects 92 ordinary tests and then two dedicated
TimescaleDB cases, each invocation using its own fresh pytest database
lifecycle. Keep a separate result for the actual hypertable run. Both passes
retain the targeted warning-as-error flags. The supplied host transcript showed the qualification container healthy
but included no pytest execution output.

## Local database-independent checks

The previous two mounted smoke scenarios passed on SQLite before the
PostgreSQL-specific key migration. The current database-independent run
passed 66 tests and three subtests in 6.40 seconds, with 28 PostgreSQL cases
deselected. Local statement coverage was 56% (5,141 measured, 2,269 missed).
Generate and validate the primary OpenAPI schema with
`uv run --locked python backend/manage.py spectacular --settings=config.settings.test --file /tmp/common-ums-openapi.yaml --validate --fail-on-warn`.

```bash
DATABASE_URL=postgresql://unused:unused@127.0.0.1:1/unused \
REDIS_CACHE_URL=redis://127.0.0.1:1/0 \
REDIS_BROKER_URL=redis://127.0.0.1:1/1 \
CELERY_RESULT_BACKEND=redis://127.0.0.1:1/2 \
uv run --locked --extra dev pytest -m 'not postgres'
```

## Isolated PostgreSQL batch

From the host repository root, run:

```bash
bash scripts/qualify_common_ums.sh
```

The script verifies the isolated Compose project, loopback binding, image,
PostgreSQL 17, and availability of TimescaleDB 2.32.1. It creates a fresh
pytest database for each invocation. Both phases show separate coverage and
warning results. If one phase fails, the script stops. After fixing the issue,
use the `postgres` or `timescale` argument to run that phase independently.
The script leaves the qualification container available for diagnosis.

The TimescaleDB tests require PostgreSQL 17 and extension 2.32.1. They test
schema upgrade with populated numeric and state tables, legacy and additional
incompatible indexes, conversion and schedule metadata, bounded query plans,
aggregate queries, and concurrent inserts. The upgrade test compares complete
synthetic history rows and checks that normal reverse migration fails before
changing a converted table. The BMS variant repeats the
primary API scenario on actual hypertables, including receipt retries.
Keep these results separate from eventual compression, restore, and load
measurements on a representative dataset.
