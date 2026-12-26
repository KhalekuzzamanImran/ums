"""Shared rate admission for authenticated edge batches."""

from contextlib import contextmanager, suppress
from functools import lru_cache
from uuid import uuid4

from django.conf import settings
from redis import Redis
from redis.exceptions import RedisError

# Keep the quota checks and reservation in one operation on the Redis primary.
# Redis time keeps all application processes on the same clock.
ADMIT = """
local clock = redis.call('TIME')
local seconds = tonumber(clock[1])
local now = seconds * 1000 + math.floor(tonumber(clock[2]) / 1000)
local window = math.floor(seconds / 60)
local wait = 60 - seconds % 60
local requests = 0
local observations = 0
local tenant = 0
if tonumber(redis.call('HGET', KEYS[1], 'window')) == window then
    requests = tonumber(redis.call('HGET', KEYS[1], 'requests'))
    observations = tonumber(redis.call('HGET', KEYS[1], 'observations'))
end
if tonumber(redis.call('HGET', KEYS[2], 'window')) == window then
    tenant = tonumber(redis.call('HGET', KEYS[2], 'observations'))
end
local volume = tonumber(ARGV[1])
if requests + 1 > tonumber(ARGV[2]) or observations + volume > tonumber(ARGV[3])
   or tenant + volume > tonumber(ARGV[4]) then
    return wait
end
redis.call('ZREMRANGEBYSCORE', KEYS[3], '-inf', now)
if redis.call('ZCARD', KEYS[3]) >= tonumber(ARGV[5]) then
    return 1
end
redis.call('HSET', KEYS[1], 'window', window, 'requests', requests + 1,
    'observations', observations + volume)
redis.call('HSET', KEYS[2], 'window', window, 'observations', tenant + volume)
redis.call('EXPIRE', KEYS[1], wait + 1)
redis.call('EXPIRE', KEYS[2], wait + 1)
redis.call('ZADD', KEYS[3], now + tonumber(ARGV[6]), ARGV[7])
redis.call('PEXPIRE', KEYS[3], tonumber(ARGV[6]))
return 0
"""


# A reservation lives for LEASE_MS. Work under it is bounded well inside that span:
# each SQL statement by STATEMENT_BUDGET_MS, and the commit by an ownership check that
# requires at least COMMIT_MARGIN_MS of the lease to remain.
LEASE_MS = 120_000
STATEMENT_BUDGET_MS = 60_000
COMMIT_MARGIN_MS = 10_000

# True only while this request's own reservation exists with enough time left.
OWNS = """
local clock = redis.call('TIME')
local now = tonumber(clock[1]) * 1000 + math.floor(tonumber(clock[2]) / 1000)
local expires = redis.call('ZSCORE', KEYS[1], ARGV[1])
if expires and tonumber(expires) - now >= tonumber(ARGV[2]) then
    return 1
end
return 0
"""


class AdmissionLimited(Exception):
    pass


class AdmissionUnavailable(Exception):
    pass


class Lease:
    """A request's own concurrency reservation; released only by its holder."""

    def __init__(self, store, key, member):
        self.store, self.key, self.member = store, key, member

    def confirm(self):
        """Raise unless the reservation is still held with the commit margin remaining.

        Call it as the last step inside the ingestion transaction: an expired lease
        rolls the work back instead of committing alongside a successor request.
        """
        try:
            owned = self.store.eval(OWNS, 1, self.key, self.member, COMMIT_MARGIN_MS)
        except RedisError as exc:
            raise AdmissionUnavailable from exc
        if not owned:
            raise AdmissionUnavailable("Concurrency lease expired before commit.")


def bound_statements(connection):
    """Bound every statement of the current transaction to the statement budget."""
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout = %s", [STATEMENT_BUDGET_MS])


@lru_cache(maxsize=4)
def _store(url):
    return Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2)


@contextmanager
def admit(tenant_id, collector_id, observations):
    requests, collector_volume, tenant_volume, concurrency = settings.EDGE_INGESTION_LIMITS
    if min(requests, collector_volume, tenant_volume, concurrency) < 1:
        raise AdmissionUnavailable
    prefix = f"common-ums:edge:v2:{{{tenant_id}}}"
    leases = f"{prefix}:{collector_id}:inflight"
    lease = uuid4().hex
    try:
        store = _store(settings.EDGE_INGESTION_REDIS_URL)
        wait = store.eval(
            ADMIT,
            3,
            f"{prefix}:{collector_id}:minute",
            f"{prefix}:minute",
            leases,
            observations,
            requests,
            collector_volume,
            tenant_volume,
            concurrency,
            LEASE_MS,
            lease,
        )
    except (RedisError, ValueError) as exc:
        raise AdmissionUnavailable from exc
    if wait:
        raise AdmissionLimited(wait)
    try:
        yield Lease(store, leases, lease)
    finally:
        # Expiry also recovers slots after a worker dies.
        with suppress(RedisError):
            store.zrem(leases, lease)
