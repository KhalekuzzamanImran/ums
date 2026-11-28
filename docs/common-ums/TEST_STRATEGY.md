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

The next batch runs the BMS and report scenarios against the actual primary
router and exercises the release switches, TLS requirement, body cap, OpenAPI
validation, buffered replay, and signed entitlement changes. It also tests
vendor transport using mocked responses. The latest suite collects 85 tests.
Retain the warning and migration teardown checks. Qualification of actual
TimescaleDB telemetry hypertables remains separate.

## Local database-independent checks

The latest local run passed 61 tests and three subtests with 24 PostgreSQL
cases deselected in 5.56 seconds. Local coverage was 56% (4,701 measured,
2,079 missed). The two mounted BMS/report smoke cases also passed on an
in-memory SQLite database in 20.91 seconds. SQLite provides only routing and
behavior feedback. Generate and validate the primary OpenAPI schema with
`uv run --locked python backend/manage.py spectacular --settings=config.settings.test --file /tmp/common-ums-openapi.yaml --validate --fail-on-warn`.


```bash
DATABASE_URL=postgresql://unused:unused@127.0.0.1:1/unused \
REDIS_CACHE_URL=redis://127.0.0.1:1/0 \
REDIS_BROKER_URL=redis://127.0.0.1:1/1 \
CELERY_RESULT_BACKEND=redis://127.0.0.1:1/2 \
uv run --locked --extra dev pytest -m 'not postgres'
```

## Isolated PostgreSQL batch

Run from the authorized Bash terminal in the repository root. The batch reuses
the exact running qualification service if present and verifies loopback.
It starts the isolated service if absent and leaves it available for diagnosis.

```bash
(
  set +x
  set -e
  compose=(docker compose -p common-ums-qualification -f infrastructure/docker/compose.qualification.yml)
  container=$(docker ps -q --filter label=com.docker.compose.project=common-ums-qualification \
    --filter label=com.docker.compose.service=postgres)
  if [ -n "$container" ]; then
    test "$(docker port "$container" 5432/tcp)" = "127.0.0.1:55432"
    test "$(docker inspect --format '{{.State.Health.Status}}' "$container")" = healthy
    COMMON_UMS_QUALIFICATION_DB_PASSWORD=$(docker exec "$container" printenv POSTGRES_PASSWORD)
    export COMMON_UMS_QUALIFICATION_DB_PASSWORD
  else
    if [ -n "$(docker ps -aq --filter label=com.docker.compose.project=common-ums-qualification)" ]; then
      printf '%s\n' 'A stopped qualification container exists. Inspect it before reusing this batch.' >&2
      exit 1
    fi
    export COMMON_UMS_QUALIFICATION_DB_PASSWORD="$(openssl rand -hex 24)"
    "${compose[@]}" up -d --wait
  fi
  test -n "$COMMON_UMS_QUALIFICATION_DB_PASSWORD"
  export DATABASE_URL="postgresql://common_ums_qualification:${COMMON_UMS_QUALIFICATION_DB_PASSWORD}@127.0.0.1:55432/common_ums_qualification"
  export REDIS_CACHE_URL=redis://127.0.0.1:1/0
  export REDIS_BROKER_URL=redis://127.0.0.1:1/1
  export CELERY_RESULT_BACKEND=redis://127.0.0.1:1/2
  uv run --locked python backend/manage.py shell --settings=config.settings.test -c '
from django.db import connection
with connection.cursor() as cursor:
    cursor.execute("SELECT current_database(), current_user, current_setting(%s)", ["server_version_num"])
    name, user, version = cursor.fetchone()
config = connection.settings_dict
assert (name, user, config["HOST"], str(config["PORT"])) == (
    "common_ums_qualification", "common_ums_qualification", "127.0.0.1", "55432"
)
assert 170000 <= int(version) < 180000
assert connection.creation._get_test_db_name() == "test_common_ums_qualification"
print("Qualification target verified")
'
  uv run --locked --extra dev pytest --ds=config.settings.test \
    -o 'addopts=-q --strict-markers' -ra \
    -W error::django.core.paginator.UnorderedObjectListWarning \
    -W error::ResourceWarning -W error::pytest.PytestUnraisableExceptionWarning \
    --cov=apps --cov=api --cov=collectors --cov-report=term
)
```

The test run creates and destroys only its disposable test database. If a
command fails, inspect its output first. Clean up the qualification project
from the same Compose file and project identity after diagnosis.
