from uuid import uuid4

from django.urls import resolve
from drf_spectacular.generators import SchemaGenerator
from drf_spectacular.validation import validate_schema
from rest_framework.test import APIClient


def test_primary_release_switches_and_openapi(settings):
    settings.EDGE_API_ENABLED = False
    settings.BMS_TELEMETRY_API_ENABLED = False
    settings.WORKSPACE_API_ENABLED = False
    settings.REPORT_API_ENABLED = False
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    edge = f"/api/v1/edge/v1/{uuid4()}/"
    endpoints = {
        edge + "configuration/": "get",
        edge + "acknowledgment/": "post",
        edge + "heartbeat/": "post",
        edge + "batches/": "post",
        f"/api/v1/bms/devices/{uuid4()}/history/": "get",
        "/api/v1/workspace/navigation/": "get",
        "/api/v1/workspace/options/": "get",
        "/api/v1/workspace/dashboards/": "get",
        "/api/v1/workspace/dashboards/environment/widgets/temperature/": "get",
        "/api/v1/reports/runs/": "post",
        f"/api/v1/reports/artifacts/{uuid4()}/": "get",
    }
    client = APIClient()
    for url, method in endpoints.items():
        assert resolve(url).func.cls.release_setting
        assert getattr(client, method)(url).status_code == 404

    schema = SchemaGenerator().get_schema(public=True)
    validate_schema(schema)
    paths = schema["paths"]
    assert paths["/api/v1/edge/v1/{collector_id}/batches/"]["post"]["requestBody"]
    assert paths["/api/v1/bms/devices/{device_id}/{series}/"]["get"]["security"]
    assert paths["/api/v1/reports/runs/"]["post"]["responses"]["202"]

    settings.EDGE_API_ENABLED = True
    assert client.get(edge + "configuration/", HTTP_AUTHORIZATION="Edge test").status_code == 403
    assert (
        client.post(
            edge + "batches/",
            b" " * (512 * 1024 + 1),
            content_type="application/json",
            secure=True,
            HTTP_AUTHORIZATION="Edge test",
        ).status_code
        == 413
    )
    for setting in ("BMS_TELEMETRY_API_ENABLED", "WORKSPACE_API_ENABLED", "REPORT_API_ENABLED"):
        setattr(settings, setting, True)
    for url, method in endpoints.items():
        if not url.startswith(edge):
            assert getattr(client, method)(url).status_code == 401
