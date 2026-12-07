import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from uuid import uuid4

import pytest
from apps.edge import admission
from redis import Redis
from redis.exceptions import ConnectionError


def test_admission_outage_fails_closed(monkeypatch):
    def unreachable(*args):
        raise ConnectionError("test outage")

    monkeypatch.setattr(admission, "_store", unreachable)
    with pytest.raises(admission.AdmissionUnavailable), admission.admit(uuid4(), uuid4(), 1):
        pytest.fail("Unavailable store admitted ingestion.")


def test_shared_edge_admission(settings):
    redis_url = os.environ.get("EDGE_TEST_DISPOSABLE_REDIS_URL")
    if not redis_url:
        pytest.skip("Run against the isolated Redis qualification instance.")
    settings.EDGE_INGESTION_REDIS_URL = redis_url
    settings.EDGE_INGESTION_LIMITS = (10, 500, 600, 1)
    tenant, first, second = uuid4(), uuid4(), uuid4()

    def accept(tenant_id, collector_id, volume):
        with admission.admit(tenant_id, collector_id, volume):
            return True

    with admission.admit(tenant, first, 200), ThreadPoolExecutor(max_workers=2) as workers:
        with pytest.raises(admission.AdmissionLimited):
            workers.submit(accept, tenant, first, 200).result()
        assert workers.submit(accept, tenant, second, 300).result()
        with pytest.raises(admission.AdmissionLimited):
            workers.submit(accept, tenant, second, 101).result()
        assert workers.submit(accept, uuid4(), second, 500).result()
    assert accept(tenant, first, 100)

    settings.EDGE_INGESTION_LIMITS = (1, 500, 600, 2)
    independent = uuid4()
    assert accept(independent, first, 1)
    with pytest.raises(admission.AdmissionLimited):
        accept(independent, first, 1)
    assert accept(independent, second, 1)


def test_late_release_preserves_replacement_lease(settings):
    redis_url = os.environ.get("EDGE_TEST_DISPOSABLE_REDIS_URL")
    if not redis_url:
        pytest.skip("Run against the isolated Redis qualification instance.")
    settings.EDGE_INGESTION_REDIS_URL = redis_url
    settings.EDGE_INGESTION_LIMITS = (10, 500, 600, 1)
    tenant, collector = uuid4(), uuid4()
    key = f"common-ums:edge:v2:{{{tenant}}}:{collector}:inflight"
    with Redis.from_url(redis_url) as store, ExitStack() as active:
        with admission.admit(tenant, collector, 1):
            [old_lease] = store.zrange(key, 0, -1)
            store.zadd(key, {old_lease: 0}, xx=True)
            active.enter_context(admission.admit(tenant, collector, 1))
        with pytest.raises(admission.AdmissionLimited), admission.admit(tenant, collector, 1):
            pytest.fail("An expired request released its successor's reservation.")


def test_expired_lease_cannot_commit(settings):
    """A request that outlives its reservation rolls back instead of committing."""

    class Store:
        def __init__(self, owned):
            self.owned = owned

        def eval(self, script, numkeys, key, member, margin):
            assert script == admission.OWNS and margin == admission.COMMIT_MARGIN_MS
            return self.owned

    admission.Lease(Store(1), "key", "member").confirm()
    with pytest.raises(admission.AdmissionUnavailable):
        admission.Lease(Store(0), "key", "member").confirm()

    def outage(*args):
        raise ConnectionError("test outage")

    broken = Store(1)
    broken.eval = outage
    with pytest.raises(admission.AdmissionUnavailable):
        admission.Lease(broken, "key", "member").confirm()


def test_lease_budget_fits_inside_the_reservation():
    assert admission.STATEMENT_BUDGET_MS + admission.COMMIT_MARGIN_MS < admission.LEASE_MS


@pytest.mark.postgres
@pytest.mark.django_db(transaction=True)
def test_ingestion_statements_are_bounded_on_postgresql():
    # transaction=True: the atomic block below is a real transaction, not a savepoint.
    from django.db import connection, transaction

    with transaction.atomic():
        admission.bound_statements(connection)
        with connection.cursor() as cursor:
            cursor.execute("SHOW statement_timeout")
            assert cursor.fetchone()[0] == "1min"
    with connection.cursor() as cursor:
        cursor.execute("SHOW statement_timeout")
        assert cursor.fetchone()[0] != "1min", "The bound must not leak past the transaction."


def test_expired_reservation_is_refused_at_commit(settings):
    redis_url = os.environ.get("EDGE_TEST_DISPOSABLE_REDIS_URL")
    if not redis_url:
        pytest.skip("Run against the isolated Redis qualification instance.")
    settings.EDGE_INGESTION_REDIS_URL = redis_url
    settings.EDGE_INGESTION_LIMITS = (10, 500, 600, 1)
    tenant, collector = uuid4(), uuid4()
    key = f"common-ums:edge:v2:{{{tenant}}}:{collector}:inflight"
    with Redis.from_url(redis_url) as store, admission.admit(tenant, collector, 1) as lease:
        lease.confirm()
        [member] = store.zrange(key, 0, -1)
        store.zadd(key, {member: 0}, xx=True)  # The lease ran out mid-request.
        with pytest.raises(admission.AdmissionUnavailable):
            lease.confirm()
