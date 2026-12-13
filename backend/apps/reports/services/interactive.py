from apps.licensing.continuity import require_platform_operation
from apps.reports.models import ReportDefinition, ReportFormat, ReportRun, ReportRunStatus
from apps.reports.services.access import may_run_organization_report, validate_parameters
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.utils import timezone


@transaction.atomic
def request_report(*, user, organization, definition_id, output_format, parameters):
    if not may_run_organization_report(user, organization, "reports.add_reportrun"):
        raise PermissionDenied
    require_platform_operation(organization.tenant, "report_generation")
    definition = ReportDefinition.objects.filter(
        Q(organization=organization) | Q(organization__isnull=True),
        public_id=definition_id,
        is_active=True,
    ).get()
    if output_format not in ReportFormat.values or output_format not in definition.allowed_formats:
        raise ValueError("Report output format is unavailable.")
    validated = validate_parameters(definition, parameters)
    from apps.reports.services.scoped_handlers import INTERACTIVE_REPORTS

    if handler := INTERACTIVE_REPORTS.get(definition.handler_key):
        handler[0](user, organization, validated)
    return ReportRun.objects.create(
        organization=organization,
        definition=definition,
        trigger_type="MANUAL",
        status=ReportRunStatus.QUEUED,
        output_format=output_format,
        parameters=validated,
        requested_by=user,
        requested_at=timezone.now(),
    )
