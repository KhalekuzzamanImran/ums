import pytest
from apps.tenancy.models import Tenant, tenant_code_validator
from django.core.exceptions import ValidationError


def test_tenant_code_is_canonicalized():
    tenant = Tenant(code="  BITOPI-East ", name="Example tenant")

    tenant.clean()

    assert tenant.code == "bitopi-east"


@pytest.mark.parametrize("code", ["", "white space", "has_underscore", "-starts-with-dash"])
def test_tenant_code_validator_rejects_invalid_codes(code):
    with pytest.raises(ValidationError):
        tenant_code_validator(code)
