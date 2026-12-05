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


class AdmissionLimited(Exception):
    pass


class AdmissionUnavailable(Exception):
    pass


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
            120_000,
            lease,
        )
    except (RedisError, ValueError) as exc:
        raise AdmissionUnavailable from exc
    if wait:
        raise AdmissionLimited(wait)
    try:
        yield
    finally:
        # Expiry also recovers slots after a worker dies.
        with suppress(RedisError):
            store.zrem(leases, lease)
