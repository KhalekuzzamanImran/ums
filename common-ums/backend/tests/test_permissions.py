from types import SimpleNamespace
from unittest.mock import patch

from api.permissions import HasActionPermission
from django.test import SimpleTestCase
from rest_framework.exceptions import PermissionDenied


class HasActionPermissionTests(SimpleTestCase):
    def setUp(self):
        self.permission = HasActionPermission()
        self.request = SimpleNamespace(
            user=SimpleNamespace(is_superuser=False),
            organization=object(),
            site_context=None,
            location_context=None,
        )

    def test_unmapped_action_is_denied(self):
        view = SimpleNamespace(
            action="metadata", required_permissions={"list": "devices.view_device"}
        )

        with self.assertRaises(PermissionDenied):
            self.permission.has_permission(self.request, view)

    def test_empty_action_map_is_denied(self):
        view = SimpleNamespace(action="list", required_permissions={})

        with self.assertRaises(PermissionDenied):
            self.permission.has_permission(self.request, view)

    def test_invalid_action_map_or_permission_is_denied(self):
        for mapping in (None, [], {"list": "devices"}):
            with self.subTest(mapping=mapping):
                view = SimpleNamespace(action="list", required_permissions=mapping)
                with self.assertRaises(PermissionDenied):
                    self.permission.has_permission(self.request, view)

    def test_mapped_action_checks_organization_permission(self):
        view = SimpleNamespace(action="list", required_permissions={"list": "devices.view_device"})

        with patch("api.permissions.PermissionService.grants") as has_permission:
            has_permission.return_value.values_list.return_value = [(None, None, None)]
            allowed = self.permission.has_permission(self.request, view)

        self.assertTrue(allowed)
        has_permission.assert_called_once_with(
            self.request.user,
            self.request.organization,
            "devices.view_device",
            site=None,
        )
