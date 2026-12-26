from copy import deepcopy
from uuid import uuid4

import pytest
from apps.reports.services.core import CsvExporter, ReportDataset
from apps.workspace.services import validate_definition
from django.urls import resolve, reverse
from rest_framework.test import APIClient


def test_mounted_platform_configuration_has_authentication_and_schema(settings):
    route = reverse("tenant-capabilities", args=[uuid4()])
    assert route.startswith("/api/v1/capabilities/tenants/")
    assert resolve(route).url_name == "tenant-capabilities"
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    assert APIClient().put(route, {}, format="json").status_code == 401
    from api.v1.urls import urlpatterns
    from drf_spectacular.generators import SchemaGenerator

    patterns = [
        item for item in urlpatterns if getattr(item, "name", None) == "tenant-capabilities"
    ]
    schema = SchemaGenerator(patterns=patterns).get_schema(public=True)
    operation = next(iter(schema["paths"].values()))["put"]
    assert operation["security"]
    assert operation["requestBody"]
    assert "200" in operation["responses"]


def test_workspace_rejects_unknown_routes_and_overlapping_widgets():
    nav = {
        "code": "bms",
        "label": "Monitoring",
        "icon": "chart",
        "route": "dashboard",
        "feature": "bms.telemetry",
        "permission": "telemetry.view_numerictelemetry",
        "children": [],
        "order": 10,
    }
    widget = {
        "code": "temp",
        "label": "Temperature",
        "kind": "numeric",
        "device": str(uuid4()),
        "metric": str(uuid4()),
        "x": 0,
        "y": 0,
        "width": 3,
        "height": 2,
    }
    definition = {
        "navigation": [nav],
        "dashboards": [{"code": "monitoring", "label": "Monitoring", "widgets": [widget]}],
    }
    validate_definition(definition)
    invalid = deepcopy(definition)
    invalid["navigation"][0]["route"] = "https://arbitrary.example"
    with pytest.raises(ValueError, match="navigation"):
        validate_definition(invalid)
    definition["dashboards"][0]["widgets"].append({**widget, "code": "humidity"})
    with pytest.raises(ValueError, match="overlap"):
        validate_definition(definition)


def test_csv_escapes_formula_from_untrusted_measurement():
    output = CsvExporter.export(ReportDataset(("value",), (("=1+1",), (-7,))))
    assert output.content == b"value\r\n'=1+1\r\n-7\r\n"


@pytest.mark.postgres
@pytest.mark.django_db
def test_mounted_capability_configuration_is_platform_only(settings):
    from apps.capabilities.services import publish_catalog
    from apps.tenancy.models import Tenant
    from apps.users.models import User

    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    admin = User.objects.create_superuser(email="platform-catalog@example.test")
    ordinary = User.objects.create_user(email="ordinary-catalog@example.test")
    tenant = Tenant.objects.create(code="catalog-test", name="Catalog")
    publish_catalog(
        {"modules": [{"code": "bms", "label": "Monitoring"}], "features": []}, actor=admin
    )
    client = APIClient()
    route = reverse("tenant-capabilities", args=[tenant.public_id])
    payload = {"modules": ["bms"], "features": []}
    client.force_authenticate(ordinary)
    assert client.put(route, payload, format="json").status_code == 403
    client.force_authenticate(admin)
    assert (
        client.put(route, {"modules": ["unknown"], "features": []}, format="json").status_code
        == 400
    )
    assert client.put(route, payload, format="json").json() == payload
