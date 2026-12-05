import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from apps.edge import admission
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
