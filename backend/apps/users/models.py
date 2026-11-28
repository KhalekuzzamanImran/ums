from apps.common.models import BaseModel
from django.contrib.auth.models import AbstractUser, UserManager
from django.db import models


class DebonairUserManager(UserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("Email is required")
        email = self.normalize_email(email)
        user = self.model(email=email, username=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user


class User(AbstractUser, BaseModel):
    email = models.EmailField(unique=True)
    username = models.CharField(max_length=254, unique=True)
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []
    objects = DebonairUserManager()

    def save(self, *args, **kwargs):
        self.username = self.email
        return super().save(*args, **kwargs)
