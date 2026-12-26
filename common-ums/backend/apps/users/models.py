from apps.common.models import BaseModel
from apps.users.managers import CommonUserManager
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models.functions import Lower, Trim


class DebonairUserManager(CommonUserManager):
    """Historical migration path retained for compatibility."""


class User(AbstractUser, BaseModel):
    email = models.EmailField(unique=True)
    username = models.CharField(max_length=254, unique=True)
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []
    objects = CommonUserManager()

    class Meta(AbstractUser.Meta):
        constraints = [
            models.UniqueConstraint(
                Lower(Trim("email")),
                name="uq_users_normalized_email",
            )
        ]

    def save(self, *args, **kwargs):
        self.email = CommonUserManager.normalize_identity_email(self.email)
        self.username = self.email
        if kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"email", "username"}
        return super().save(*args, **kwargs)
