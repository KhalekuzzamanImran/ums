import secrets
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from apps.users.models import User
from asgiref.sync import async_to_sync
from django.contrib.auth.backends import ModelBackend


@pytest.fixture
def raw_password():
    return secrets.token_urlsafe(32)


def test_create_regular_user(raw_password):

    with patch.object(User, "save") as mocked_save:
        user = User.objects.create_user(
            email="operator@example.com",
            password=raw_password,
        )

    assert user.email == "operator@example.com"
    assert user.username == user.email
    assert user.check_password(raw_password)
    assert user.is_active is True
    assert user.is_staff is False
    assert user.is_superuser is False

    mocked_save.assert_called_once()


def test_create_superuser(raw_password):

    with patch.object(User, "save") as mocked_save:
        user = User.objects.create_superuser(
            email="admin@example.com",
            password=raw_password,
        )

    assert user.email == "admin@example.com"
    assert user.username == user.email
    assert user.check_password(raw_password)
    assert user.is_active is True
    assert user.is_staff is True
    assert user.is_superuser is True

    mocked_save.assert_called_once()


def test_email_domain_is_normalized():
    with patch.object(User, "save"):
        user = User.objects.create_user(
            email="operator@EXAMPLE.COM",
        )

    assert user.email == "operator@example.com"
    assert user.username == user.email


def test_identity_email_trims_whitespace_and_normalizes_case():
    with patch.object(User, "save"):
        user = User.objects.create_user(email="  Operator@EXAMPLE.COM  ")

    assert user.email == "operator@example.com"
    assert user.username == user.email


def test_natural_key_lookup_normalizes_email():
    expected = object()
    with patch.object(User.objects, "get", return_value=expected) as mocked_get:
        result = User.objects.get_by_natural_key("  Operator@EXAMPLE.COM  ")

    assert result is expected
    mocked_get.assert_called_once_with(email="operator@example.com")


def test_user_creation_requires_email():
    with pytest.raises(ValueError, match="Email is required"):
        User.objects.create_user(email="")


def test_user_creation_rejects_invalid_email():
    with pytest.raises(ValueError, match="Enter a valid email address"):
        User.objects.create_user(email="not-an-email")


@pytest.mark.parametrize(
    ("flag", "message"),
    [
        ("is_staff", "Regular users must have is_staff=False."),
        ("is_superuser", "Regular users must have is_superuser=False."),
    ],
)
def test_regular_user_cannot_be_created_with_privileged_flags(flag, message):
    with pytest.raises(ValueError, match=message):
        User.objects.create_user(email="operator@example.com", **{flag: True})


def test_superuser_requires_staff_status():
    with pytest.raises(
        ValueError,
        match="Superuser must have is_staff=True.",
    ):
        User.objects.create_superuser(
            email="admin@example.com",
            is_staff=False,
        )


def test_superuser_requires_superuser_status():
    with pytest.raises(
        ValueError,
        match="Superuser must have is_superuser=True.",
    ):
        User.objects.create_superuser(
            email="admin@example.com",
            is_superuser=False,
        )


def test_user_without_password_has_unusable_password():
    with patch.object(User, "save"):
        user = User.objects.create_user(
            email="operator@example.com",
            password=None,
        )

    assert user.has_usable_password() is False


def test_inactive_user_is_rejected_by_django_authentication_backend():
    user = User(is_active=False)

    assert ModelBackend().user_can_authenticate(user) is False


def test_identity_migration_aborts_on_normalized_conflicts_without_deleting_accounts():
    migration = import_module(
        "apps.users.migrations.0002_common_user_manager_and_normalized_email_constraint"
    )
    duplicate_query = MagicMock()
    duplicate_query.exists.return_value = True
    users = MagicMock()
    normalized_emails = users.objects.using.return_value
    normalized_emails = normalized_emails.annotate.return_value
    normalized_emails = normalized_emails.values.return_value
    normalized_emails = normalized_emails.annotate.return_value
    normalized_emails = normalized_emails.filter.return_value
    normalized_emails.values_list.return_value = duplicate_query
    app_registry = MagicMock()
    app_registry.get_model.return_value = users
    schema_editor = SimpleNamespace(connection=SimpleNamespace(alias="default"))

    with pytest.raises(RuntimeError, match="duplicate identities exist"):
        migration.reject_duplicate_normalized_emails(app_registry, schema_editor)

    users.objects.using.return_value.delete.assert_not_called()


def test_async_regular_user_creation_uses_identity_policy(raw_password):
    with patch.object(User, "asave", new_callable=AsyncMock) as mocked_asave:
        user = async_to_sync(User.objects.acreate_user)(
            email=" Operator@EXAMPLE.COM ",
            password=raw_password,
        )

    assert user.email == "operator@example.com"
    assert user.username == user.email
    assert user.check_password(raw_password)
    assert user.is_staff is False
    assert user.is_superuser is False
    mocked_asave.assert_awaited_once()


def test_async_superuser_creation_enforces_privilege_flags():
    with patch.object(User, "asave", new_callable=AsyncMock) as mocked_asave:
        user = async_to_sync(User.objects.acreate_superuser)(email="admin@example.com")

    assert user.is_active is True
    assert user.is_staff is True
    assert user.is_superuser is True
    mocked_asave.assert_awaited_once()
