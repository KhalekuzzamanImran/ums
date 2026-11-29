#!/usr/bin/env bash
set +x
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
stage=${1:-all}
case "$stage" in
  all|postgres|timescale|bms-timescale) ;;
  *) printf 'Usage: bash scripts/qualify_common_ums.sh [all|postgres|timescale|bms-timescale]\n' >&2
     exit 2 ;;
esac

compose=(docker compose -p common-ums-qualification -f infrastructure/docker/compose.qualification.yml)
project=label=com.docker.compose.project=common-ums-qualification
service=label=com.docker.compose.service=postgres
container=$(docker ps -q --filter "$project" --filter "$service")
if [[ -z "$container" ]]; then
  if [[ -n "$(docker ps -aq --filter "$project")" ]]; then
    printf 'Inspect the stopped qualification project before retrying.\n' >&2
    exit 1
  fi
  export COMMON_UMS_QUALIFICATION_DB_PASSWORD="$(openssl rand -hex 24)"
  "${compose[@]}" up -d --wait
  container=$(docker ps -q --filter "$project" --filter "$service")
fi
test -n "$container"
test "$(docker port "$container" 5432/tcp)" = "127.0.0.1:55432"
test "$(docker inspect --format '{{.State.Health.Status}}' "$container")" = healthy
test "$(docker inspect --format '{{.Config.Image}}' "$container")" = timescale/timescaledb:2.32.1-pg17
COMMON_UMS_QUALIFICATION_DB_PASSWORD=$(docker exec "$container" printenv POSTGRES_PASSWORD)
if [[ ! "$COMMON_UMS_QUALIFICATION_DB_PASSWORD" =~ ^[a-zA-Z0-9._~-]+$ ]]; then
  printf 'The disposable project password must use URL-safe characters.\n' >&2
  exit 1
fi
export DATABASE_URL="postgresql://common_ums_qualification:${COMMON_UMS_QUALIFICATION_DB_PASSWORD}@127.0.0.1:55432/common_ums_qualification"
export REDIS_CACHE_URL=redis://127.0.0.1:1/0
export REDIS_BROKER_URL=redis://127.0.0.1:1/1
export CELERY_RESULT_BACKEND=redis://127.0.0.1:1/2

uv run --locked python backend/manage.py shell --settings=config.settings.test -c '
from django.db import connection
with connection.cursor() as cursor:
    cursor.execute("SELECT current_database(), current_user, current_setting(%s)", ["server_version_num"])
    name, user, version = cursor.fetchone()
    cursor.execute("SELECT default_version FROM pg_available_extensions WHERE name = %s", ["timescaledb"])
    available_timescale = cursor.fetchone()
config = connection.settings_dict
assert (name, user, config["HOST"], str(config["PORT"])) == (
    "common_ums_qualification", "common_ums_qualification", "127.0.0.1", "55432"
)
assert 170000 <= int(version) < 180000
assert connection.creation._get_test_db_name() == "test_common_ums_qualification"
assert available_timescale == ("2.32.1",), available_timescale
print(f"Verified PostgreSQL {version}, available TimescaleDB {available_timescale[0]}")
'
coverage_dir=$(mktemp -d /tmp/common-ums-qualification.XXXXXX)
printf 'Coverage data directory: %s\n' "$coverage_dir"
pytest_args=(
  --ds=config.settings.test -o 'addopts=-q --strict-markers' -ra
  -W error::django.core.paginator.UnorderedObjectListWarning
  -W error::ResourceWarning -W error::pytest.PytestUnraisableExceptionWarning
  --cov=apps --cov=api --cov=collectors --cov-report=term
)
if [[ "$stage" == all || "$stage" == postgres ]]; then
  printf '\nOrdinary PostgreSQL qualification\n'
  COVERAGE_FILE="$coverage_dir/postgres.coverage" \
    uv run --locked --extra dev pytest "${pytest_args[@]}" -m 'not timescale'
fi
if [[ "$stage" == all || "$stage" == timescale ]]; then
  printf '\nActual TimescaleDB hypertable qualification\n'
  COVERAGE_FILE="$coverage_dir/timescale.coverage" \
    uv run --locked --extra dev pytest "${pytest_args[@]}" -m timescale
fi
if [[ "$stage" == bms-timescale ]]; then
  printf '\nBMS onboarding and workflow on TimescaleDB\n'
  COVERAGE_FILE="$coverage_dir/bms-timescale.coverage" \
    uv run --locked --extra dev pytest "${pytest_args[@]}" -m timescale \
    'backend/tests/test_bms_vertical_slice.py::test_bms_collector_to_scoped_telemetry[timescale]'
fi
