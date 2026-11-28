from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from threading import Barrier
from types import SimpleNamespace

import pytest
from apps.users.models import User
from django.apps import apps
from django.db import IntegrityError, connection, connections, transaction

pytestmark = [pytest.mark.postgres, pytest.mark.django_db(transaction=True)]


def test_database_constraint_rejects_case_and_space_variant_email():
    User.objects.create_user(email="identity@example.com")
    conflicting_user = User(
        email=" IDENTITY@EXAMPLE.COM ",
        username="legacy-distinct-username",
    )

    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.bulk_create([conflicting_user])


def test_migration_preflight_reports_conflicts_without_deleting_accounts():
    constraint = next(
        constraint
        for constraint in User._meta.constraints
        if constraint.name == "uq_users_normalized_email"
    )
    migration = import_module(
        "apps.users.migrations.0002_common_user_manager_and_normalized_email_constraint"
    )
    removed = False
    try:
        with connection.schema_editor() as editor:
            editor.remove_constraint(User, constraint)
            removed = True
        User.objects.bulk_create(
            [
                User(email="MigrationConflict@example.com", username="migration-conflict-1"),
                User(email=" migrationconflict@EXAMPLE.COM ", username="migration-conflict-2"),
            ]
        )
        with pytest.raises(RuntimeError, match="duplicate identities exist"):
            migration.reject_duplicate_normalized_emails(
                apps, SimpleNamespace(connection=connection)
            )
        assert User.objects.filter(username__startswith="migration-conflict-").count() == 2
    finally:
        User.objects.filter(username__startswith="migration-conflict-").delete()
        if removed:
            with connection.schema_editor() as editor:
                editor.add_constraint(User, constraint)


def test_concurrent_normalized_identity_creation_has_one_winner():
    barrier = Barrier(2)

    def create_identity(email):
        try:
            barrier.wait(timeout=10)
            User.objects.create_user(email=email)
        except IntegrityError:
            return "conflict"
        finally:
            connections.close_all()
        return "created"

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(
            executor.map(
                create_identity,
                ("race@example.com", " RACE@EXAMPLE.COM "),
            )
        )

    assert sorted(outcomes) == ["conflict", "created"]
    assert User.objects.filter(email="race@example.com").count() == 1
