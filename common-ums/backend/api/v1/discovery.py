"""Authorized discovery for the platform frontend (additive, ``DISCOVERY_API_ENABLED``).

- ``auth/me/workspaces/``: the organizations, units, sites and locations the caller's
  *current* memberships cover, derived from the same grant resolution that every
  resource read uses (``PermissionService.memberships`` + ``ResourceScope``). It needs no
  resource-view permission, returns only identifiers, codes, names and parent links,
  and grants nothing: each later read is re-authorized.
- ``metric-bindings/``: device measurements the caller may read as dashboard widgets,
  computed with the dashboard read rule (BMS telemetry feature, license, action grant
  and scope) and paginated in the database, so counts never include unreadable devices.
- ``reports/definitions/`` and ``reports/runs/mine/``: definitions available to a caller
  who may request organization reports, and the caller's own recent runs.
- ``search/``: bounded, per-type search over locations, devices, equipment and
  controllers inside the caller's grants. Unreadable types return nothing, so results
  and counts never reveal inaccessible resources.
"""

from api.organization_scope import resolve_organization_scope, resolve_tenant
from api.release import ReleaseControlledView
from apps.business.models import UtilityRollupRevision
from apps.business.services.utility_rollups import authorize_utility_rollup
from apps.capabilities.effective import BMS_TELEMETRY
from apps.catalog.models import Utility
from apps.configuration.models import EquipmentAsset
from apps.devices.models import BacnetController, Device
from apps.metrics.models import DeviceModelMetric
from apps.organizations.models import Location, Organization
from apps.organizations.services.access import PermissionService, ResourceScope
from apps.reports.models import ReportArtifact, ReportDefinition, ReportRun
from apps.reports.services.access import may_run_organization_report
from apps.tenancy.models import TenantMembership
from apps.workspace.operation_queries import _authorized_devices
from apps.workspace.services import _published, navigation
from apps.workspace.template_catalog import TEMPLATE_PREFIX, TEMPLATES
from django.conf import settings
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.db.models import F, Q
from django.urls import path
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

ORGANIZATION_LIMIT = 50
NODE_LIMIT = 500
BINDING_PAGE = 50
SEARCH_LIMIT = 10
RUN_LIMIT = 50
NO_STORE = {"Cache-Control": "private, no-store"}

LATEST = {
    "NUMERIC": "telemetry.view_latestnumerictelemetry",
    "STATE": "telemetry.view_lateststatetelemetry",
}
HISTORY = {"NUMERIC": "telemetry.view_numerictelemetry", "STATE": "telemetry.view_statetelemetry"}
LATEST_KINDS = {"NUMERIC": ["kpi", "numeric", "gauge"], "STATE": ["status"]}
HISTORY_KINDS = {"NUMERIC": ["line", "bar", "area", "table"], "STATE": ["table"]}


class DiscoveryView(ReleaseControlledView):
    release_setting = "DISCOVERY_API_ENABLED"
    permission_classes = [IsAuthenticated]


def _member(request, organization):
    if not (
        TenantMembership.objects.current(timezone.now())
        .filter(user=request.user, tenant_id=organization.tenant_id)
        .exists()
    ):
        raise PermissionDenied("Organization is not accessible.")


# A. Accessible workspaces -----------------------------------------------------------


class WorkspaceNode(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    parent = serializers.UUIDField(allow_null=True)
    granted = serializers.BooleanField()


class WorkspaceOrganization(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    access = serializers.ChoiceField(choices=["ORGANIZATION", "RESTRICTED"])
    units = WorkspaceNode(many=True)
    sites = WorkspaceNode(many=True)
    locations = WorkspaceNode(many=True)
    truncated = serializers.BooleanField()


class AccessibleWorkspaces(serializers.Serializer):
    organizations = WorkspaceOrganization(many=True)
    truncated = serializers.BooleanField()


def _node(row, parent, granted):
    return {
        "id": row.public_id,
        "code": row.code,
        "name": row.name,
        "parent": parent,
        "granted": granted,
    }


def workspace_tree(user, organization):
    """The minimal hierarchy a user's current memberships cover in one organization."""
    memberships = PermissionService.memberships(user, organization)
    if not memberships.exists():
        return None
    scope = ResourceScope.from_grants(memberships, organization)
    active_sites = organization.sites.filter(is_active=True)
    if scope.organization_wide:
        units = organization.units.filter(is_active=True)
        sites = active_sites
        locations = Location.objects.filter(site__in=active_sites, is_active=True)
        granted_sites = set(sites.values_list("pk", flat=True))
        granted_locations = None  # every location is in scope
    else:
        units = organization.units.filter(pk__in=scope.units, is_active=True)
        locations = Location.objects.filter(
            Q(pk__in=scope.locations) | Q(site_id__in=scope.sites),
            site__in=active_sites,
            is_active=True,
        )
        # A location grant needs its site as a (non-granted) navigation container.
        container_sites = set(
            Location.objects.filter(pk__in=scope.locations).values_list("site_id", flat=True)
        )
        sites = active_sites.filter(pk__in=scope.sites | container_sites)
        granted_sites = scope.sites
        granted_locations = scope.locations
    units = list(units.order_by("name", "pk")[: NODE_LIMIT + 1])
    sites = list(sites.select_related("concern").order_by("name", "pk")[: NODE_LIMIT + 1])
    locations = list(
        locations.select_related("site", "parent_location").order_by("site_id", "name", "pk")[
            : NODE_LIMIT + 1
        ]
    )
    truncated = any(len(rows) > NODE_LIMIT for rows in (units, sites, locations))
    units, sites, locations = units[:NODE_LIMIT], sites[:NODE_LIMIT], locations[:NODE_LIMIT]
    unit_ids = {unit.pk: unit.public_id for unit in units}
    location_ids = {location.pk: location.public_id for location in locations}
    site_ids = {site.pk: site.public_id for site in sites}
    return {
        "id": organization.public_id,
        "code": organization.code,
        "name": organization.name,
        "access": "ORGANIZATION" if scope.organization_wide else "RESTRICTED",
        "units": [_node(unit, unit_ids.get(unit.parent_unit_id), True) for unit in units],
        "sites": [
            _node(site, unit_ids.get(site.concern_id), site.pk in granted_sites) for site in sites
        ],
        "locations": [
            {
                **_node(
                    location,
                    location_ids.get(location.parent_location_id),
                    granted_locations is None
                    or location.pk in granted_locations
                    or location.site_id in granted_sites,
                ),
                "site": site_ids.get(location.site_id),
            }
            for location in locations
            if location.site_id in site_ids
        ],
        "truncated": truncated,
    }


class MyWorkspacesView(DiscoveryView):
    """Workspaces the caller can enter in the selected tenant (``X-Tenant-ID``)."""

    @extend_schema(responses=AccessibleWorkspaces)
    def get(self, request):
        tenant = resolve_tenant(request)
        organizations = list(
            Organization.objects.filter(tenant=tenant, is_active=True).order_by("name", "pk")
        )
        result = []
        for organization in organizations:
            tree = workspace_tree(request.user, organization)
            if tree is not None:
                result.append(tree)
            if len(result) > ORGANIZATION_LIMIT:
                break
        return Response(
            {
                "organizations": result[:ORGANIZATION_LIMIT],
                "truncated": len(result) > ORGANIZATION_LIMIT,
            },
            headers=NO_STORE,
        )


# B. Measurement discovery -----------------------------------------------------------


class BindingQuery(serializers.Serializer):
    site = serializers.UUIDField(required=False)
    location = serializers.UUIDField(required=False)
    device = serializers.UUIDField(required=False)
    value_type = serializers.ChoiceField(choices=["NUMERIC", "STATE"], required=False)
    q = serializers.CharField(required=False, min_length=1, max_length=100)
    page = serializers.IntegerField(required=False, min_value=1, max_value=1000, default=1)


class MetricBindingRow(serializers.Serializer):
    device = serializers.DictField()
    metric = serializers.DictField()
    widget_kinds = serializers.ListField(child=serializers.CharField())


class MetricBindingPage(serializers.Serializer):
    results = MetricBindingRow(many=True)
    page = serializers.IntegerField()
    has_next = serializers.BooleanField()


def _readable(request, permission):
    try:
        return set(
            _authorized_devices(
                request, {}, feature=BMS_TELEMETRY, permission=permission, inbox=False
            ).values_list("pk", flat=True)
        )
    except DjangoPermissionDenied:
        return set()


class MetricBindingsView(DiscoveryView):
    @extend_schema(parameters=[BindingQuery], responses=MetricBindingPage)
    def get(self, request):
        organization, _ = resolve_organization_scope(request)
        _member(request, organization)
        query = BindingQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        params = query.validated_data
        readable = {
            (kind, value_type): _readable(request, permissions[value_type])
            for kind, permissions in (("latest", LATEST), ("history", HISTORY))
            for value_type in ("NUMERIC", "STATE")
        }
        device_ids = set().union(*readable.values())
        # Every device condition sits in one filter() call so that it constrains the
        # same join as the annotated device; separate calls would join independently.
        devices_q = Q(device_model__devices__pk__in=device_ids)
        for field in ("site", "location"):
            if field in params:
                devices_q &= Q(**{f"device_model__devices__{field}__public_id": params[field]})
        if "device" in params:
            devices_q &= Q(device_model__devices__public_id=params["device"])
        if "q" in params:
            text = params["q"]
            devices_q &= (
                Q(metric__name__icontains=text)
                | Q(metric__code__icontains=text)
                | Q(display_name__icontains=text)
                | Q(device_model__devices__name__icontains=text)
                | Q(device_model__devices__code__icontains=text)
            )
        rows = DeviceModelMetric.objects.filter(
            devices_q, is_active=True, metric__is_active=True
        ).annotate(device_pk=F("device_model__devices__pk"))
        if "value_type" in params:
            rows = rows.filter(metric__value_type=params["value_type"])
        start = (params["page"] - 1) * BINDING_PAGE
        page = list(
            rows.select_related("metric__canonical_unit").order_by("device_pk", "sort_order", "pk")[
                start : start + BINDING_PAGE + 1
            ]
        )
        devices = {
            device.pk: device
            for device in Device.objects.filter(
                pk__in={row.device_pk for row in page}
            ).select_related("site", "location")
        }
        results = []
        for row in page[:BINDING_PAGE]:
            device, value_type = devices[row.device_pk], row.metric.value_type
            kinds = [
                *(
                    LATEST_KINDS.get(value_type, [])
                    if device.pk in readable[("latest", value_type)]
                    else []
                ),
                *(
                    HISTORY_KINDS.get(value_type, [])
                    if device.pk in readable[("history", value_type)]
                    else []
                ),
            ]
            unit = row.metric.canonical_unit
            results.append(
                {
                    "device": {
                        "id": device.public_id,
                        "code": device.code,
                        "name": device.name,
                        "site": device.site.public_id,
                        "location": device.location.public_id if device.location_id else None,
                    },
                    "metric": {
                        "id": row.public_id,
                        "code": row.metric.code,
                        "name": row.display_name or row.metric.name,
                        "value_type": value_type,
                        "unit": unit.symbol if unit else None,
                    },
                    "widget_kinds": sorted(set(kinds)),
                }
            )
        return Response(
            {"results": results, "page": params["page"], "has_next": len(page) > BINDING_PAGE},
            headers=NO_STORE,
        )


# C. Report definitions and history ---------------------------------------------------


class ReportDefinitionRow(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    description = serializers.CharField()
    data_source = serializers.CharField()
    allowed_formats = serializers.ListField(child=serializers.CharField())
    default_format = serializers.CharField()
    requires_period = serializers.BooleanField()
    parameters = serializers.ListField(child=serializers.DictField())


class ReportDefinitionList(serializers.Serializer):
    results = ReportDefinitionRow(many=True)


class ReportRunRow(serializers.Serializer):
    id = serializers.UUIDField()
    definition = serializers.DictField()
    run_state = serializers.CharField()
    output_format = serializers.CharField()
    requested_at = serializers.DateTimeField()
    finished_at = serializers.DateTimeField(allow_null=True)
    row_count = serializers.IntegerField(allow_null=True)
    error_code = serializers.CharField()
    artifact_id = serializers.UUIDField(allow_null=True)


class ReportRunList(serializers.Serializer):
    results = ReportRunRow(many=True)


def _report_organization(request):
    organization, site = resolve_organization_scope(request)
    if site is not None:
        raise PermissionDenied("Organization-wide report context is required.")
    if not may_run_organization_report(request.user, organization, "reports.add_reportrun"):
        raise PermissionDenied("Organization report access is required.")
    return organization


class ReportDefinitionsView(DiscoveryView):
    @extend_schema(responses=ReportDefinitionList)
    def get(self, request):
        organization = _report_organization(request)
        definitions = (
            ReportDefinition.objects.filter(
                Q(organization=organization) | Q(organization__isnull=True), is_active=True
            )
            .prefetch_related("parameters")
            .order_by("name", "pk")[:200]
        )
        results = []
        for definition in definitions:
            parameters = sorted(definition.parameters.all(), key=lambda p: (p.display_order, p.key))
            keys = {parameter.key for parameter in parameters}
            results.append(
                {
                    "id": definition.public_id,
                    "code": definition.code,
                    "name": definition.name,
                    "description": definition.description,
                    "data_source": definition.data_source,
                    "allowed_formats": definition.allowed_formats,
                    "default_format": definition.default_format,
                    "requires_period": {"start", "end"} <= keys,
                    "parameters": [
                        {
                            "key": parameter.key,
                            "label": parameter.label,
                            "data_type": parameter.data_type,
                            "required": parameter.is_required,
                            "default": definition.default_parameters.get(
                                parameter.key, parameter.default_value
                            ),
                            "validation": parameter.validation,
                        }
                        for parameter in parameters
                    ],
                }
            )
        return Response({"results": results}, headers=NO_STORE)


class MyReportRunsView(DiscoveryView):
    @extend_schema(responses=ReportRunList)
    def get(self, request):
        organization = _report_organization(request)
        runs = list(
            ReportRun.objects.filter(organization=organization, requested_by=request.user)
            .select_related("definition")
            .order_by("-requested_at", "-pk")[:RUN_LIMIT]
        )
        now = timezone.now()
        artifacts = {}
        for artifact in ReportArtifact.objects.filter(
            Q(expires_at__isnull=True) | Q(expires_at__gt=now),
            report_run__in=runs,
            status="AVAILABLE",
            deleted_at__isnull=True,
        ).order_by("created_at"):
            artifacts[artifact.report_run_id] = artifact.public_id
        return Response(
            {
                "results": [
                    {
                        "id": run.public_id,
                        "definition": {"id": run.definition.public_id, "name": run.definition.name},
                        "run_state": run.status,
                        "output_format": run.output_format,
                        "requested_at": run.requested_at,
                        "finished_at": run.finished_at,
                        "row_count": run.row_count,
                        "error_code": run.error_code,
                        "artifact_id": artifacts.get(run.pk),
                    }
                    for run in runs
                ]
            },
            headers=NO_STORE,
        )


class ReportRollupQuery(serializers.Serializer):
    q = serializers.CharField(max_length=64, required=False)


class ReportRollup(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    revision = serializers.IntegerField()
    utility = serializers.CharField()


class ReportRollupPage(serializers.Serializer):
    results = ReportRollup(many=True)


class ReportRollupRevisionsView(DiscoveryView):
    @extend_schema(parameters=[ReportRollupQuery], responses=ReportRollupPage)
    def get(self, request):
        if not settings.UTILITY_ANALYTICS_API_ENABLED:
            raise NotFound
        organization = _report_organization(request)
        query = ReportRollupQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        revisions = UtilityRollupRevision.objects.filter(organization=organization)
        if search := query.validated_data.get("q"):
            revisions = revisions.filter(code__icontains=search)
        candidates = revisions.order_by("-created_at", "-pk")[:100]
        results = []
        for revision in candidates:
            try:
                utility, _, _, _ = authorize_utility_rollup(
                    request.user, organization, revision, site=None, location=None
                )
            except DjangoPermissionDenied:
                continue
            results.append(
                {
                    "id": revision.public_id,
                    "code": revision.code,
                    "revision": revision.revision,
                    "utility": utility.code,
                }
            )
        return Response({"results": results}, headers=NO_STORE)


# G. Search --------------------------------------------------------------------------


class SearchQuery(serializers.Serializer):
    q = serializers.CharField(min_length=2, max_length=100, trim_whitespace=True)


class SearchHit(serializers.Serializer):
    type = serializers.CharField()
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    site = serializers.UUIDField(allow_null=True)
    location = serializers.UUIDField(allow_null=True)


class SearchResult(serializers.Serializer):
    results = SearchHit(many=True)
    truncated = serializers.ListField(child=serializers.CharField())


def _scope(user, organization, permission):
    return ResourceScope.from_grants(
        PermissionService.grants(user, organization, permission), organization
    )


def _in_scope(queryset, scope, site_field, location_field):
    if scope.organization_wide:
        return queryset
    if not (scope.sites or scope.locations):
        return queryset.none()
    return queryset.filter(
        Q(**{f"{site_field}__in": scope.sites}) | Q(**{f"{location_field}__in": scope.locations})
    )


class SearchView(DiscoveryView):
    @extend_schema(parameters=[SearchQuery], responses=SearchResult)
    def get(self, request):
        organization, site = resolve_organization_scope(request)
        _member(request, organization)
        query = SearchQuery(data=request.query_params)
        if not query.is_valid():
            raise ValidationError(query.errors)
        text = query.validated_data["q"]
        user = request.user
        sources = [
            (
                "location",
                Location.objects.filter(
                    site__organization=organization, site__is_active=True, is_active=True
                ),
                "organizations.view_location",
                "site_id",
                "pk",
                "site",
                None,
            ),
            (
                "device",
                Device.objects.filter(
                    organization=organization, site__is_active=True, is_active=True
                ),
                "devices.view_device",
                "site_id",
                "location_id",
                "site",
                "location",
            ),
            (
                "equipment",
                EquipmentAsset.objects.filter(
                    device__organization=organization, device__is_active=True, is_active=True
                ),
                "configuration.view_equipmentasset",
                "device__site_id",
                "device__location_id",
                "device__site",
                "device__location",
            ),
            (
                "controller",
                BacnetController.objects.filter(
                    endpoint__device__organization=organization, endpoint__device__is_active=True
                ),
                "devices.view_bacnetcontroller",
                "endpoint__device__site_id",
                "endpoint__device__location_id",
                "endpoint__device__site",
                "endpoint__device__location",
            ),
        ]
        names = {
            "location": (Q(name__icontains=text) | Q(code__icontains=text)),
            "device": (Q(name__icontains=text) | Q(code__icontains=text)),
            "equipment": (
                Q(device__name__icontains=text)
                | Q(device__code__icontains=text)
                | Q(template__name__icontains=text)
            ),
            "controller": (
                Q(endpoint__device__name__icontains=text)
                | Q(endpoint__device__code__icontains=text)
            ),
        }
        results, truncated = [], []
        for (
            kind,
            queryset,
            permission,
            site_field,
            location_field,
            _site_path,
            _location_path,
        ) in sources:
            scoped = _in_scope(
                queryset, _scope(user, organization, permission), site_field, location_field
            )
            if site is not None:
                scoped = scoped.filter(**{site_field: site.pk})
            if request.location_context is not None:
                scoped = scoped.filter(**{location_field: request.location_context.pk})
            rows = list(scoped.filter(names[kind]).order_by("pk")[: SEARCH_LIMIT + 1])
            if len(rows) > SEARCH_LIMIT:
                truncated.append(kind)
            for row in rows[:SEARCH_LIMIT]:
                results.append(self._hit(kind, row))
        return Response({"results": results, "truncated": truncated}, headers=NO_STORE)

    @staticmethod
    def _hit(kind, row):
        if kind == "location":
            return {
                "type": kind,
                "id": row.public_id,
                "code": row.code,
                "name": row.name,
                "site": row.site.public_id,
                "location": row.public_id,
            }
        device = {
            "device": row,
            "equipment": getattr(row, "device", None),
            "controller": getattr(getattr(row, "endpoint", None), "device", None),
        }[kind]
        return {
            "type": kind,
            "id": row.public_id,
            "code": device.code,
            "name": device.name if kind != "equipment" else f"{device.name} ({row.template.name})",
            "site": device.site.public_id,
            "location": device.location.public_id if device.location_id else None,
        }


class UtilityReference(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    description = serializers.CharField()


class UtilityDashboardLink(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    template = serializers.CharField()


class UtilityDashboardEntry(serializers.Serializer):
    utility = UtilityReference()
    dashboards = UtilityDashboardLink(many=True)


class UtilityDashboardMap(serializers.Serializer):
    results = UtilityDashboardEntry(many=True)


def _visible_routes(items):
    """Navigation codes and labels the caller may open in the current scope."""
    found = {}
    for item in items:
        found[item["code"]] = item["label"]
        found |= _visible_routes(item["children"])
    return found


class UtilityDashboardsView(DiscoveryView):
    """Map each active catalog utility to the published utility dashboards the caller may open.

    The link is declarative: a published template instance whose template declares the
    utility. Visibility is the workspace navigation's own authorization for the current
    organization, site or location context, so no dashboard appears that navigation hides.
    """

    @extend_schema(responses=UtilityDashboardMap)
    def get(self, request):
        organization, _site = resolve_organization_scope(request)
        _member(request, organization)
        routes = _visible_routes(navigation(request))
        linked = {}
        for record in _published(organization).get("templates", []):
            template = TEMPLATES.get(record.get("template"))
            code = record.get("instance")
            if template is None or template.utility is None or not code:
                continue
            label = routes.get(TEMPLATE_PREFIX + code)
            if label is None:
                continue
            linked.setdefault(template.utility, []).append(
                {"code": code, "label": label, "template": template.code}
            )
        results = [
            {
                "utility": {
                    "id": utility.public_id,
                    "code": utility.code,
                    "name": utility.name,
                    "description": utility.description,
                },
                "dashboards": sorted(linked.get(utility.code, []), key=lambda item: item["label"]),
            }
            for utility in Utility.objects.filter(is_active=True).order_by("name")
        ]
        return Response({"results": results}, headers=NO_STORE)


urlpatterns = [
    path("auth/me/workspaces/", MyWorkspacesView.as_view(), name="me-workspaces"),
    path("metric-bindings/", MetricBindingsView.as_view(), name="metric-bindings"),
    path("reports/definitions/", ReportDefinitionsView.as_view(), name="report-definitions"),
    path(
        "reports/rollup-revisions/",
        ReportRollupRevisionsView.as_view(),
        name="report-rollup-revisions",
    ),
    path("reports/runs/mine/", MyReportRunsView.as_view(), name="my-report-runs"),
    path("search/", SearchView.as_view(), name="search"),
    path(
        "workspace/utility-dashboards/",
        UtilityDashboardsView.as_view(),
        name="utility-dashboards",
    ),
]
