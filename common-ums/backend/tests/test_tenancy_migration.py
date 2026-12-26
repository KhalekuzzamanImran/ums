import pytest
from django.apps import apps
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

pytestmark = [pytest.mark.postgres, pytest.mark.django_db(transaction=True)]


def test_tenancy_upgrade_preserves_existing_identity_and_organization():
    previous = [("organizations", "0002_initial"), ("tenancy", None)]
    pre_upgrade = [("organizations", "0002_initial")]
    current = [
        ("organizations", "0004_organizationmembership_location_and_more"),
        ("tenancy", "0002_tenantmembership"),
    ]
    executor = MigrationExecutor(connection)
    try:
        executor.migrate(previous)
        executor = MigrationExecutor(connection)
        old_apps = executor.loader.project_state(pre_upgrade).apps
        user = old_apps.get_model("users", "User").objects.create(
            email="legacy@example.com", username="legacy@example.com"
        )
        org = old_apps.get_model("organizations", "Organization").objects.create(
            code="LEGACY", name="Legacy organization"
        )
        role = old_apps.get_model("organizations", "Role").objects.create(
            organization_id=org.pk, code="LEGACY", name="Legacy role"
        )
        grant = old_apps.get_model("organizations", "OrganizationMembership").objects.create(
            organization_id=org.pk, user_id=user.pk, role_id=role.pk
        )
        new_apps = executor.migrate(current).apps
        upgraded = new_apps.get_model("organizations", "Organization").objects.get(pk=org.pk)
        assert upgraded.public_id == org.public_id
        assert upgraded.tenant_id is None
        assert (
            new_apps.get_model("users", "User").objects.get(pk=user.pk).public_id == user.public_id
        )
        assert not new_apps.get_model("tenancy", "TenantMembership").objects.exists()
        upgraded_grant = new_apps.get_model("organizations", "OrganizationMembership").objects.get(
            pk=grant.pk
        )
        assert upgraded_grant.organization_id == org.pk
        assert upgraded_grant.role_id == role.pk
        assert upgraded_grant.tenant_id is None
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    # Flush uses the live registry, not the historical migration state.
    flush_tables = set(connection.introspection.django_table_names(only_existing=True))
    for model_name in ("BacnetController", "BacnetPoint"):
        assert apps.get_model("devices", model_name)._meta.db_table in flush_tables
