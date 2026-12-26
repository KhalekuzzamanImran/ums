from uuid import UUID

from apps.business.models import EmissionInventoryRevision, UtilityRollupRevision
from apps.business.services.emissions import authorize_emission_inventory, emission_history
from apps.business.services.utility_rollups import authorize_utility_rollup, read_utility_rollup
from apps.workspace.indicator_dashboards import validate_bound_dashboards
from apps.workspace.services import _published
from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied

# Site comparison and utility distribution render the per-site and per-source
# shares that the rollup read already returns.
KINDS = {"rollup_total", "rollup_trend", "emissions", "site_comparison", "utility_distribution"}


def _binding(widget, organization):
    model = EmissionInventoryRevision if widget["kind"] == "emissions" else UtilityRollupRevision
    return model.objects.get(public_id=widget["revision"], organization=organization)


def validate_analytics_dashboards(organization, dashboards):
    def bind(widget):
        kind = widget["kind"]
        if not isinstance(kind, str) or kind not in KINDS:
            raise ValueError("Invalid analytics widget kind.")
        raw = widget["revision"]
        if not isinstance(raw, str) or str(UUID(raw)) != raw:
            raise ValueError("Use a canonical revision UUID.")
        try:
            _binding(widget, organization)
        except ObjectDoesNotExist as exc:
            raise ValueError("Analytics revision is unavailable in this organization.") from exc

    validate_bound_dashboards(dashboards, {"revision", "kind"}, bind)


def _context(request):
    return {"site": request.site_context, "location": request.location_context}


def _authorized_revision(request, widget):
    org = request.organization
    revision = _binding(widget, org)
    if widget["kind"] == "emissions":
        if not settings.ESG_API_ENABLED:
            raise PermissionDenied
        authorize_emission_inventory(request.user, org, revision, **_context(request))
    else:
        if not settings.UTILITY_ANALYTICS_API_ENABLED:
            raise PermissionDenied
        authorize_utility_rollup(request.user, org, revision, **_context(request))
    return revision


def visible_analytics_dashboards(request):
    dashboards = []
    for dashboard in _published(request.organization).get("analytics_dashboards", []):
        widgets = []
        for widget in dashboard["widgets"]:
            try:
                revision = _authorized_revision(request, widget)
            except (ObjectDoesNotExist, PermissionDenied):
                continue
            widgets.append({**widget, "unit": revision.definition["unit"]})
        if widgets:
            dashboards.append({**dashboard, "widgets": widgets})
    return dashboards


def read_analytics_widget(request, dashboard_code, widget_code, *, start, end, bucket_hours=None):
    org, user = request.organization, request.user
    for dashboard in _published(org).get("analytics_dashboards", []):
        if dashboard["code"] != dashboard_code:
            continue
        for widget in dashboard["widgets"]:
            if widget["code"] != widget_code:
                continue
            revision = _authorized_revision(request, widget)
            if (bucket_hours is not None) != (widget["kind"] == "rollup_trend"):
                raise ValueError("Specify bucket_hours for a rollup trend only.")
            if widget["kind"] == "emissions":
                return widget["kind"], emission_history(
                    user,
                    org,
                    revision,
                    start=start,
                    end=end,
                    limit=20,
                    **_context(request),
                )
            return widget["kind"], read_utility_rollup(
                user,
                org,
                revision,
                start=start,
                end=end,
                allow_partial=False,
                bucket_hours=bucket_hours,
                **_context(request),
            )
    raise PermissionDenied
