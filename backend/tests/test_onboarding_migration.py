"""Upgrade and reversal qualification for the only schema change since e4edd06.

`configuration.0005_onboarding_revision` adds onboarding evidence. Reversing
it drops that evidence table (a documented limitation) but must preserve every
other row, its ownership provenance and constraints. After re-applying the
migration, reapplying the same manifest must change no configuration.
"""

from datetime import UTC, datetime

import pytest
from apps.configuration.models import EquipmentAsset, OnboardingRevision
from apps.configuration.services.onboarding import apply_onboarding
from apps.devices.models import Device
from apps.organizations.models import Location, OrganizationMembership
from apps.telemetry.models import NumericTelemetry
from apps.tenancy.models import Tenant
from apps.workspace.models import WorkspaceRevision
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from .test_onboarding import platform as platform
from .test_onboarding import utility_manifest

pytestmark = [pytest.mark.postgres, pytest.mark.django_db(transaction=True)]

BEFORE = [("configuration", "0004_equipmenttemplate_measurement_roles_and_more")]


def _snapshot():
    return {
        "tenants": sorted(Tenant.objects.values_list("public_id", "status")),
        "locations": sorted(
            Location.objects.values_list("public_id", "parent_location__public_id")
        ),
        "memberships": OrganizationMembership.objects.count(),
        "devices": sorted(Device.objects.values_list("public_id", "organization__public_id")),
        "assets": sorted(EquipmentAsset.objects.values_list("public_id", "system__public_id")),
        "workspace": sorted(WorkspaceRevision.objects.values_list("public_id", "version")),
        "telemetry": sorted(
            NumericTelemetry.objects.values_list(
                "event_key",
                "observed_tenant_id",
                "observed_organization_id",
                "observed_site_id",
                "observed_location_id",
            )
        ),
    }


def test_onboarding_revision_migration_reverses_and_reapplies_without_data_loss(platform):
    admin = platform
    manifest = utility_manifest()
    applied = apply_onboarding(manifest, actor=admin)
    genset = Device.objects.get(public_id=applied["references"]["genset"])
    measurement = genset.device_model.model_metrics.get(public_id=applied["references"]["energy_m"])
    tenant = genset.organization.tenant
    NumericTelemetry.objects.create(
        device=genset,
        device_model_metric=measurement,
        observed_at=datetime(2025, 1, 1, 1, tzinfo=UTC),
        value=96,
        quality="GOOD",
        source_protocol="MODBUS_TCP",
        event_key="migration-sample",
        ingestion_batch_id=1,
        observed_tenant_id=tenant.public_id,
        observed_organization_id=genset.organization.public_id,
        observed_site_id=genset.site.public_id,
        observed_location_id=genset.location.public_id,
    )
    before = _snapshot()
    assert OnboardingRevision.objects.count() == 1
    executor = MigrationExecutor(connection)
    try:
        executor.migrate(BEFORE)
        tables = connection.introspection.table_names()
        assert OnboardingRevision._meta.db_table not in tables
        assert _snapshot() == before
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    assert _snapshot() == before
    assert not OnboardingRevision.objects.exists(), "Reversal drops onboarding evidence."
    reapplied = apply_onboarding(manifest, actor=admin)
    assert "CREATED" not in {action["action"] for action in reapplied["actions"]}
    assert reapplied["references"] == applied["references"]
    assert OnboardingRevision.objects.count() == 1 and _snapshot() == before
    # The re-created table enforces its constraints again.
    revision = OnboardingRevision.objects.get()
    with pytest.raises(IntegrityError), transaction.atomic():
        OnboardingRevision.objects.create(
            tenant=revision.tenant,
            organization=revision.organization,
            version=revision.version,
            schema=revision.schema,
            checksum=revision.checksum,
            manifest={},
            applied_by=admin,
        )
