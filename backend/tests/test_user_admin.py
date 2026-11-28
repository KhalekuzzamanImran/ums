from apps.users.admin import UserCreationForm
from apps.users.models import User
from django.contrib import admin
from django.test import SimpleTestCase


class UserAdminTests(SimpleTestCase):
    def test_custom_user_is_registered_with_email_creation_form(self):
        self.assertTrue(admin.site.is_registered(User))
        self.assertTrue({"email", "password1", "password2"}.issubset(UserCreationForm.base_fields))
