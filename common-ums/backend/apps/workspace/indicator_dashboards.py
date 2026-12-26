from uuid import UUID

from apps.business.services.indicators import (
    authorize_indicator_period,
    indicator_history,
    scoped_formula,
)
from apps.workspace.services import (
    _code,
    _label,
    _published,
    validate_display,
    validate_widget_layout,
)
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied

WIDGET_LIMIT = 20


def validate_bound_dashboards(dashboards, extra_fields, validate_binding):
    alternatives = (extra_fields,) if isinstance(extra_fields, set) else extra_fields
    if not isinstance(dashboards, list) or len(dashboards) > 8:
        raise ValueError("Use at most eight bound dashboards.")
    seen, count = set(), 0
    for dashboard in dashboards:
        if (
            not isinstance(dashboard, dict)
            or dashboard.keys() != {"code", "label", "widgets"}
            or not _code(dashboard["code"])
            or dashboard["code"] in seen
            or not _label(dashboard["label"])
            or not isinstance(dashboard["widgets"], list)
        ):
            raise ValueError("Invalid dashboard.")
        seen.add(dashboard["code"])
        codes, occupied = set(), set()
        for widget in dashboard["widgets"]:
            count += 1
            if (
                count > WIDGET_LIMIT
                or not isinstance(widget, dict)
                or not any(
                    widget.keys() - {"display"}
                    == {"code", "label", "x", "y", "width", "height"} | fields
                    for fields in alternatives
                )
                or not _code(widget["code"])
                or widget["code"] in codes
                or not _label(widget["label"])
            ):
                raise ValueError("Invalid indicator widget or widget limit exceeded.")
            codes.add(widget["code"])
            validate_widget_layout(widget, occupied)
            validate_display(widget)
            validate_binding(widget)


def validate_indicator_dashboards(organization, dashboards):
    def bind(widget):
        if not isinstance(widget["formula"], str):
            raise ValueError("Indicator bindings must use canonical UUIDs.")
        try:
            formula_id = UUID(widget["formula"])
            if str(formula_id) != widget["formula"]:
                raise ValueError("Indicator bindings must use canonical UUIDs.")
            scoped_formula(organization, formula_id)
        except ObjectDoesNotExist as exc:
            raise ValueError("Indicator binding is unavailable in this organization.") from exc

    validate_bound_dashboards(dashboards, {"formula"}, bind)


def visible_indicator_dashboards(request, *, start, end):
    organization = request.organization
    context = {
        "site": request.site_context,
        "location": request.location_context,
        "start": start,
        "end": end,
    }
    dashboards = []
    for dashboard in _published(organization).get("indicator_dashboards", []):
        widgets = []
        for widget in dashboard["widgets"]:
            try:
                formula = scoped_formula(organization, widget["formula"])
                authorize_indicator_period(request.user, organization, formula, **context)
            except (ObjectDoesNotExist, PermissionDenied, ValueError):
                continue
            widgets.append({**widget, "unit": formula.derived_metric.unit.code})
        if widgets:
            dashboards.append({**dashboard, "widgets": widgets})
    return dashboards


def read_indicator_widget(request, dashboard_code, widget_code, **period):
    organization = request.organization
    for dashboard in _published(organization).get("indicator_dashboards", []):
        if dashboard["code"] != dashboard_code:
            continue
        for widget in dashboard["widgets"]:
            if widget["code"] == widget_code:
                formula = scoped_formula(organization, widget["formula"])
                return indicator_history(
                    request.user,
                    organization,
                    formula,
                    site=request.site_context,
                    location=request.location_context,
                    **period,
                )
    raise PermissionDenied
