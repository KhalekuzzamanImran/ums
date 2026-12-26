from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from apps.capabilities.effective import BMS_EDGE, EffectiveCapabilities
from apps.edge.models import EdgeCollector
from apps.edge.services import register_collector
from apps.organizations.models import Organization, OrganizationUnit, Site
from apps.tenancy.models import Tenant
from apps.users.models import User
from django.core.exceptions import PermissionDenied
from django.db import connections

pytestmark = [pytest.mark.postgres, pytest.mark.django_db(transaction=True)]


def test_simultaneous_collector_registration_enforces_tenant_capacity():
    tenant = Tenant.objects.create(code="capacity-test", name="Capacity")
    org = Organization.objects.create(tenant=tenant, code="ORG", name="Organization")
    unit = OrganizationUnit.objects.create(
        organization=org, code="C", name="Concern", type="CONCERN"
    )
    site = Site.objects.create(organization=org, concern=unit, code="S", name="Site")
    actor = User.objects.create_superuser(email="capacity-admin@example.test")
    ready = Barrier(2)
    entitlement = EffectiveCapabilities(frozenset({"bms"}), {BMS_EDGE: ()}, 1, 1)

    def run(name):
        try:
            ready.wait(timeout=10)
            register_collector(
                actor=actor, tenant_id=tenant.public_id, site_id=site.public_id, name=name
            )
        except PermissionDenied:
            return False
        finally:
            connections.close_all()
        return True

    with (
        patch("apps.edge.services.effective_capabilities", return_value=entitlement),
        patch(
            "apps.licensing.entitlements.evaluate_license",
            return_value=SimpleNamespace(status="VALID"),
        ),
        ThreadPoolExecutor(max_workers=2) as executor,
    ):
        outcomes = list(executor.map(run, ("First", "Second")))
    assert sorted(outcomes) == [False, True]
    assert EdgeCollector.objects.filter(site=site, is_active=True).count() == 1
