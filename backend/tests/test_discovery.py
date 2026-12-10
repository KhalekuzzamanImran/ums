"""Workspace, measurement, report-definition and search discovery (additive)."""

from datetime import timedelta

import pytest
from apps.configuration.services.equipment_catalog import UTILITIES
from apps.devices.models import Device
from apps.organizations.models import (
    Location,
    Organization,
    OrganizationMembership,
    OrganizationUnit,
    Role,
    Site,
)
from apps.reports.models import ReportDefinition, ReportParameter, ReportRun
from apps.tenancy.models import MembershipStatus, TenantMembership
from apps.users.models import User
from apps.workspace.template_catalog import SCHEMA, apply_templates
from django.contrib.auth.models import Permission
from django.utils import timezone
from rest_framework.test import APIClient

from .test_customer_scenarios import Platform, utility_manifest
from .test_worker_tenant_scope import resources as resources
from .test_workspace_templates import _customer, _instance, _minimal_instances

WORKSPACES = "/api/v1/auth/me/workspaces/"
BINDINGS = "/api/v1/metric-bindings/"
DEFINITIONS = "/api/v1/reports/definitions/"
RUNS = "/api/v1/reports/runs/mine/"
SEARCH = "/api/v1/search/"
ROLLUP_REVISIONS = "/api/v1/reports/rollup-revisions/"
UTILITY_DASHBOARDS = "/api/v1/workspace/utility-dashboards/"


def _client(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def _member(tenant, email):
    user = User.objects.create_user(email=email)
    TenantMembership.objects.create(tenant=tenant, user=user, status=MembershipStatus.ACTIVE)
    return user


@pytest.fixture
def hierarchy(resources, settings):
    settings.DISCOVERY_API_ENABLED = True
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    (tenant, other), (endpoint, _) = resources
    org, site = endpoint.device.organization, endpoint.device.site
    second_org = Organization.objects.create(code="second", name="Second org", tenant=tenant)
    second_concern = OrganizationUnit.objects.create(
        organization=second_org, type="CONCERN", code="C2", name="Second concern"
    )
    Site.objects.create(
        organization=second_org, concern=second_concern, code="X", name="Second org site"
    )
    unit = OrganizationUnit.objects.create(
        organization=org, type="CONCERN", code="U2", name="North"
    )
    north = Site.objects.create(organization=org, concern=unit, code="N", name="North site")
    building = Location.objects.create(site=site, code="B1", name="Building 1")
    floor = Location.objects.create(site=site, parent_location=building, code="F1", name="Floor 1")
    room = Location.objects.create(site=site, parent_location=floor, code="R1", name="Room 1")
    annex = Location.objects.create(site=site, code="B2", name="Annex")
    role = Role.objects.create(organization=org, code="NOPERMS", name="No resource permissions")
    second_role = Role.objects.create(
        organization=second_org, code="NOPERMS", name="No resource permissions"
    )
    users = {}

    def grant(name, organization=org, member_role=role, **scope):
        user = users.get(name) or _member(tenant, f"{name}@example.test")
        users[name] = user
        return OrganizationMembership.objects.create(
            user=user, organization=organization, role=member_role, **scope
        )

    grant("org")
    grant("concern", organization_unit=unit)
    grant("site", site=site)
    grant("building", location=building)
    grant("floor", location=floor)
    grant("expired", site=site, valid_to=timezone.now() - timedelta(minutes=1))
    grant("future", site=site, valid_from=timezone.now() + timedelta(days=1))
    grant("revoked", site=site).__class__.objects.filter(user=users["revoked"]).update(
        is_active=False
    )
    grant("multi", site=north)
    grant("multi", organization=second_org, member_role=second_role)
    users["none"] = _member(tenant, "none@example.test")
    return {
        "tenant": tenant,
        "other": other,
        "org": org,
        "second_org": second_org,
        "site": site,
        "north": north,
        "unit": unit,
        "building": building,
        "floor": floor,
        "room": room,
        "annex": annex,
        "users": users,
    }


def _workspaces(hierarchy, name):
    response = _client(hierarchy["users"][name]).get(
        WORKSPACES, HTTP_X_TENANT_ID=str(hierarchy["tenant"].public_id)
    )
    assert response.status_code == 200, response.content
    assert response["Cache-Control"] == "private, no-store"
    return {row["code"]: row for row in response.json()["organizations"]}


def _names(nodes, granted=None):
    return {node["name"] for node in nodes if granted is None or node["granted"] is granted}


@pytest.mark.django_db
def test_workspaces_follow_effective_grants_without_resource_view_permissions(hierarchy):
    org = hierarchy["org"].code
    full = _workspaces(hierarchy, "org")[org]
    assert full["access"] == "ORGANIZATION"
    assert _names(full["sites"]) == {"Site", "North site"}
    assert _names(full["locations"]) == {"Building 1", "Floor 1", "Room 1", "Annex"}

    concern = _workspaces(hierarchy, "concern")[org]
    assert (concern["access"], _names(concern["units"]), _names(concern["sites"])) == (
        "RESTRICTED",
        {"North"},
        {"North site"},
    )
    assert concern["sites"][0]["parent"] == str(hierarchy["unit"].public_id)

    site = _workspaces(hierarchy, "site")[org]
    assert _names(site["sites"], granted=True) == {"Site"} and site["units"] == []
    assert _names(site["locations"], granted=True) == {"Building 1", "Floor 1", "Room 1", "Annex"}

    building = _workspaces(hierarchy, "building")[org]
    # The building's site is a navigation container, not a grant.
    assert _names(building["sites"], granted=False) == {"Site"}
    assert _names(building["locations"], granted=True) == {"Building 1", "Floor 1", "Room 1"}
    floor = _workspaces(hierarchy, "floor")[org]
    assert _names(floor["locations"]) == {"Floor 1", "Room 1"}
    by_name = {node["name"]: node for node in floor["locations"]}
    # A parent outside the granted subtree is not disclosed.
    assert by_name["Floor 1"]["parent"] is None
    assert by_name["Room 1"]["parent"] == str(hierarchy["floor"].public_id)
    assert by_name["Room 1"]["site"] == str(hierarchy["site"].public_id)
    assert set(by_name["Room 1"]) == {"id", "code", "name", "parent", "granted", "site"}


@pytest.mark.django_db
def test_expired_future_revoked_and_absent_grants_list_nothing(hierarchy):
    for name in ("expired", "future", "revoked", "none"):
        assert _workspaces(hierarchy, name) == {}, name
    multi = _workspaces(hierarchy, "multi")
    assert set(multi) == {hierarchy["org"].code, "second"}
    assert _names(multi[hierarchy["org"].code]["sites"]) == {"North site"}
    assert multi["second"]["access"] == "ORGANIZATION"


@pytest.mark.django_db
def test_workspaces_require_tenant_membership_and_switch(hierarchy, settings):
    user = hierarchy["users"]["org"]
    foreign = _client(user).get(WORKSPACES, HTTP_X_TENANT_ID=str(hierarchy["other"].public_id))
    assert foreign.status_code == 403
    assert (
        APIClient().get(WORKSPACES, HTTP_X_TENANT_ID=str(hierarchy["tenant"].public_id)).status_code
        == 401
    )
    TenantMembership.objects.filter(user=user).update(status=MembershipStatus.INACTIVE)
    assert (
        _client(user)
        .get(WORKSPACES, HTTP_X_TENANT_ID=str(hierarchy["tenant"].public_id))
        .status_code
        == 403
    )
    settings.DISCOVERY_API_ENABLED = False
    assert (
        _client(user)
        .get(WORKSPACES, HTTP_X_TENANT_ID=str(hierarchy["tenant"].public_id))
        .status_code
        == 404
    )


# Measurement, report and search discovery ----------------------------------------------


@pytest.fixture
def customer(resources, settings, monkeypatch):
    data = _customer(resources, settings, monkeypatch)
    settings.DISCOVERY_API_ENABLED = True
    return data


def _headers(customer, **extra):
    return {
        "HTTP_X_TENANT_ID": str(customer["tenant"].public_id),
        "HTTP_X_ORGANIZATION_ID": str(customer["org"].public_id),
        **extra,
    }


@pytest.mark.django_db
def test_metric_bindings_list_only_readable_measurements_with_supported_widgets(customer):
    client = _client(customer["reader"])
    body = client.get(BINDINGS, **_headers(customer)).json()
    rows = {(row["device"]["code"], row["metric"]["code"]): row for row in body["results"]}
    primary = customer["devices"]["ELECTRICITY"]
    energy = rows[(primary.code, "energy")]
    assert energy["metric"]["unit"] == "kWh"
    assert energy["widget_kinds"] == sorted(
        ["kpi", "numeric", "gauge", "line", "bar", "area", "table"]
    )
    # STATE history is readable, latest state is not granted: only table.
    assert rows[(primary.code, "run_state")]["widget_kinds"] == ["table"]
    assert body["has_next"] is False
    filtered = client.get(
        BINDINGS,
        {"q": "energy", "value_type": "NUMERIC", "device": str(primary.public_id)},
        **_headers(customer),
    ).json()
    assert {row["metric"]["code"] for row in filtered["results"]} == {"energy"}
    # A device-name match returns that device's measurements, and only that device's.
    named = client.get(BINDINGS, {"q": "THERMAL_ENERGY"}, **_headers(customer)).json()["results"]
    assert {row["device"]["code"] for row in named} == {"THERMAL_ENERGY"}
    assert {row["metric"]["code"] for row in named} == {"energy", "output", "run_state"}
    one = client.get(BINDINGS, {"device": str(primary.public_id)}, **_headers(customer)).json()
    assert {row["device"]["id"] for row in one["results"]} == {str(primary.public_id)}

    # Revoking history and latest grants empties the list instead of failing open.
    for codename in ("view_numerictelemetry", "view_latestnumerictelemetry", "view_statetelemetry"):
        customer["role"].permissions.remove(Permission.objects.get(codename=codename))
    assert client.get(BINDINGS, **_headers(customer)).json()["results"] == []


@pytest.mark.django_db
def test_metric_bindings_are_narrowed_to_granted_sites(customer):
    org, site = customer["org"], customer["site"]
    remote_site = Site.objects.create(
        organization=org, concern=site.concern, code="R", name="Remote"
    )
    remote = Device.objects.create(
        organization=org,
        site=remote_site,
        device_model=customer["devices"]["ELECTRICITY"].device_model,
        code="REMOTE",
        name="Remote",
    )
    narrow = _member(customer["tenant"], "narrow@example.test")
    OrganizationMembership.objects.create(
        user=narrow, organization=org, role=customer["role"], site=remote_site
    )
    body = _client(narrow).get(BINDINGS, **_headers(customer)).json()
    assert {row["device"]["code"] for row in body["results"]} == {remote.code}
    outsider = User.objects.create_user(email="outsider@example.test")
    assert _client(outsider).get(BINDINGS, **_headers(customer)).status_code == 403
    assert (
        _client(customer["reader"]).get(BINDINGS, {"page": 0}, **_headers(customer)).status_code
        == 400
    )


@pytest.mark.django_db
def test_report_definitions_and_own_history(customer):
    org, reader = customer["org"], customer["reader"]
    definition = ReportDefinition.objects.create(
        organization=org,
        code="energy",
        name="Energy",
        data_source="BMS",
        handler_key="bms.history",
        default_format="CSV",
        allowed_formats=["CSV"],
    )
    for order, key in enumerate(("device", "metric", "start", "end")):
        ReportParameter.objects.create(
            definition=definition,
            key=key,
            label=key.title(),
            data_type="string",
            is_required=True,
            display_order=order,
        )
    ReportDefinition.objects.create(
        organization=customer["other"].organizations.get(),
        code="foreign",
        name="Foreign",
        data_source="BMS",
        handler_key="x",
        default_format="CSV",
    )
    client = _client(reader)
    assert client.get(DEFINITIONS, **_headers(customer)).status_code == 403  # no report grant yet
    customer["role"].permissions.add(Permission.objects.get(codename="add_reportrun"))
    body = client.get(DEFINITIONS, **_headers(customer)).json()
    assert [row["code"] for row in body["results"]] == ["energy"]
    assert body["results"][0]["requires_period"] is True
    assert [p["key"] for p in body["results"][0]["parameters"]] == [
        "device",
        "metric",
        "start",
        "end",
    ]
    other_user = _member(customer["tenant"], "colleague@example.test")
    now = timezone.now()
    for user in (reader, other_user):
        ReportRun.objects.create(
            organization=org,
            definition=definition,
            status="SUCCEEDED",
            output_format="CSV",
            parameters={},
            requested_by=user,
            requested_at=now,
        )
    runs = client.get(RUNS, **_headers(customer)).json()["results"]
    assert len(runs) == 1 and runs[0]["artifact_id"] is None
    site_context = _headers(customer, HTTP_X_SITE_ID=str(customer["site"].public_id))
    assert client.get(DEFINITIONS, **site_context).status_code == 403


@pytest.mark.postgres
@pytest.mark.django_db
def test_rollup_discovery_requires_authority_over_each_report_source(settings):
    settings.DISCOVERY_API_ENABLED = True
    result = Platform(settings).onboard(
        utility_manifest(), ["alerts", "business", "maintenance", "notifications", "utility"]
    )
    headers = {
        "HTTP_X_TENANT_ID": result["tenant"],
        "HTTP_X_ORGANIZATION_ID": result["organization"],
    }
    analyst = User.objects.get(email="analyst@scenario-utility.test")
    client = _client(analyst)
    response = client.get(ROLLUP_REVISIONS, **headers)
    assert response.status_code == 200
    assert result["references"]["org_energy"] in {row["id"] for row in response.json()["results"]}
    assert client.get(ROLLUP_REVISIONS, {"q": "zz-no-such-revision"}, **headers).json() == {
        "results": []
    }
    role = analyst.organization_memberships.get().role
    role.permissions.remove(Permission.objects.get(codename="view_numerictelemetry"))
    assert client.get(ROLLUP_REVISIONS, **headers).json() == {"results": []}
    operator = _client(User.objects.get(email="operator@scenario-utility.test"))
    assert operator.get(ROLLUP_REVISIONS, **headers).status_code == 403


@pytest.mark.django_db
def test_search_is_bounded_and_never_reveals_unreadable_resources(customer):
    client = _client(customer["reader"])
    assert client.get(SEARCH, {"q": "x"}, **_headers(customer)).status_code == 400
    assert client.get(SEARCH, {"q": "y" * 101}, **_headers(customer)).status_code == 400
    # The reader holds equipment-asset view but no device or location view.
    body = client.get(SEARCH, {"q": "Device"}, **_headers(customer)).json()
    assert {(hit["type"], hit["code"]) for hit in body["results"]} == {("equipment", "D")}
    customer["role"].permissions.add(Permission.objects.get(codename="view_device"))
    body = client.get(SEARCH, {"q": "Device"}, **_headers(customer)).json()
    assert {hit["type"] for hit in body["results"]} == {"equipment", "device"}
    for index in range(12):
        Device.objects.create(
            organization=customer["org"],
            site=customer["site"],
            device_model=customer["devices"]["ELECTRICITY"].device_model,
            code=f"PUMP{index}",
            name=f"Pump {index}",
        )
    pumps = client.get(SEARCH, {"q": "pump"}, **_headers(customer)).json()
    assert len(pumps["results"]) == 10 and pumps["truncated"] == ["device"]
    foreign = {
        "HTTP_X_TENANT_ID": str(customer["other"].public_id),
        "HTTP_X_ORGANIZATION_ID": str(customer["other"].organizations.get().public_id),
    }
    assert client.get(SEARCH, {"q": "Device"}, **foreign).status_code == 403


def _publish_utility_dashboards(customer):
    instances = _minimal_instances(customer)
    manifest = {
        "schema": SCHEMA,
        "base": "published",
        "groups": [{"code": "utilities", "label": "Utilities", "icon": "utility", "order": 10}],
        "instances": [
            _instance("executive", "executive", instances["executive"]),
            _instance(
                "electricity",
                "power",
                instances["electricity"],
                navigation={"group": "utilities", "order": 1},
            ),
            _instance(
                "water", "water", instances["water"], navigation={"group": "utilities", "order": 2}
            ),
        ],
    }
    apply_templates(customer["org"].public_id, manifest, actor=customer["admin"], publish=True)


def _mapping(client, customer, **extra):
    response = client.get(UTILITY_DASHBOARDS, **_headers(customer, **extra))
    assert response.status_code == 200, response.content
    return {row["utility"]["code"]: row["dashboards"] for row in response.json()["results"]}


@pytest.mark.django_db
def test_utility_dashboards_follow_template_declarations_and_navigation_authorization(customer):
    client = _client(customer["reader"])
    # Nothing published: every active utility is listed without dashboards.
    assert all(not links for links in _mapping(client, customer).values())
    _publish_utility_dashboards(customer)
    mapping = _mapping(client, customer)
    assert set(mapping) == set(UTILITIES)
    # The instance code "power" is linked by its template, not by its name.
    assert mapping["ELECTRICITY"] == [
        {"code": "power", "label": "Power", "template": "electricity"}
    ]
    assert [link["code"] for link in mapping["WATER"]] == ["water"]
    assert mapping["STEAM"] == []
    # The organization-scoped executive template is not a utility dashboard.
    assert all(link["code"] != "executive" for links in mapping.values() for link in links)

    # A site context keeps site-scoped utility dashboards; a foreign site is refused.
    site = _mapping(client, customer, HTTP_X_SITE_ID=str(customer["site"].public_id))
    assert [link["code"] for link in site["ELECTRICITY"]] == ["power"]

    # Revoking the measurement grants hides the dashboards navigation hides.
    for codename in PERMISSIONS_TO_REVOKE:
        customer["role"].permissions.remove(Permission.objects.get(codename=codename))
    assert all(not links for links in _mapping(client, customer).values())


PERMISSIONS_TO_REVOKE = (
    "view_numerictelemetry",
    "view_latestnumerictelemetry",
    "view_equipmentasset",
)


@pytest.mark.django_db
def test_utility_dashboards_require_membership_and_release_switch(customer, settings):
    _publish_utility_dashboards(customer)
    outsider = User.objects.create_user(email="utility-outsider@example.test")
    assert _client(outsider).get(UTILITY_DASHBOARDS, **_headers(customer)).status_code == 403
    assert _client(customer["reader"]).get(UTILITY_DASHBOARDS).status_code in {400, 403}
    settings.DISCOVERY_API_ENABLED = False
    assert (
        _client(customer["reader"]).get(UTILITY_DASHBOARDS, **_headers(customer)).status_code == 404
    )
