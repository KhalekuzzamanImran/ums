from django.contrib.auth.models import UserManager
from django.core.exceptions import ValidationError
from django.core.validators import validate_email


class CommonUserManager(UserManager):
    """Create and look up users using a canonical email identity."""

    use_in_migrations = True

    @classmethod
    def normalize_identity_email(cls, email):
        if not isinstance(email, str) or not email.strip():
            raise ValueError("Email is required")

        normalized = email.strip().lower()
        try:
            validate_email(normalized)
        except ValidationError as exc:
            raise ValueError("Enter a valid email address") from exc
        return normalized

    def get_by_natural_key(self, username):
        email = self.normalize_identity_email(username)
        return self.get(**{self.model.USERNAME_FIELD: email})

    async def aget_by_natural_key(self, username):
        email = self.normalize_identity_email(username)
        return await self.aget(**{self.model.USERNAME_FIELD: email})

    def _create_user(self, email, password, **extra_fields):
        email = self.normalize_identity_email(email)
        extra_fields["username"] = email
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    async def _acreate_user(self, email, password, **extra_fields):
        email = self.normalize_identity_email(email)
        extra_fields["username"] = email
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        await user.asave(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        if extra_fields["is_staff"] is not False:
            raise ValueError("Regular users must have is_staff=False.")
        if extra_fields["is_superuser"] is not False:
            raise ValueError("Regular users must have is_superuser=False.")
        return self._create_user(email, password, **extra_fields)

    create_user.alters_data = True

    async def acreate_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        if extra_fields["is_staff"] is not False:
            raise ValueError("Regular users must have is_staff=False.")
        if extra_fields["is_superuser"] is not False:
            raise ValueError("Regular users must have is_superuser=False.")
        return await self._acreate_user(email, password, **extra_fields)

    acreate_user.alters_data = True

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)
        self._validate_superuser_flags(extra_fields)
        return self._create_user(email, password, **extra_fields)

    create_superuser.alters_data = True

    async def acreate_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)
        self._validate_superuser_flags(extra_fields)
        return await self._acreate_user(email, password, **extra_fields)

    acreate_superuser.alters_data = True

    @staticmethod
    def _validate_superuser_flags(extra_fields):
        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True.")
