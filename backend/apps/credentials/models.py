import json
import os

from apps.common.models import ActiveModel
from apps.organizations.models import Organization
from cryptography.fernet import Fernet, InvalidToken
from django.core.exceptions import ValidationError
from django.db import models


class CredentialType(models.TextChoices):
    SNMP_V2C = "SNMP_V2C", "SNMP v1/v2c"
    SNMP_V3 = "SNMP_V3", "SNMP v3"
    USER_PASSWORD = "USER_PASSWORD", "Username/Password"
    TOKEN = "TOKEN", "Token"


class CredentialProfile(ActiveModel):
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="credentials"
    )
    name = models.CharField(max_length=150)
    credential_type = models.CharField(max_length=30, choices=CredentialType.choices)
    key_id = models.CharField(max_length=20)
    encrypted_secret = models.BinaryField(editable=False)
    username_hint = models.CharField(max_length=150, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "name"], name="uq_credential_org_name")
        ]

    @staticmethod
    def _keys():
        raw = os.getenv("CREDENTIAL_ENCRYPTION_KEYS", "")
        keys = {}
        for item in raw.split(","):
            if ":" in item:
                key_id, value = item.split(":", 1)
                keys[key_id] = value.encode()
        return keys

    def set_secret(self, value: dict) -> None:
        key_id = os.getenv("CREDENTIAL_ACTIVE_KEY_ID", "")
        key = self._keys().get(key_id)
        if not key:
            raise ValidationError("Active credential encryption key is unavailable")
        self.key_id = key_id
        self.encrypted_secret = Fernet(key).encrypt(
            json.dumps(value, separators=(",", ":")).encode()
        )

    def resolve_secret(self) -> dict:
        key = self._keys().get(self.key_id)
        if not key:
            raise ValidationError("Credential decryption key is unavailable")
        try:
            return json.loads(Fernet(key).decrypt(bytes(self.encrypted_secret)).decode())
        except InvalidToken as exc:
            raise ValidationError("Credential cannot be decrypted") from exc

    def __str__(self):
        return self.name
