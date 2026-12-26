from datetime import datetime
from pathlib import Path

from apps.audit.services.writer import AuditWriter
from apps.licensing.continuity import require_platform_operation
from apps.organizations.services.access import PermissionService
from apps.reports.models import ReportArtifact, ReportFormat, ReportRun, ReportRunStatus
from apps.tenancy.models import TenantMembership
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.utils import timezone

FORMATS = {
    ReportFormat.CSV: ("csv", "text/csv"),
    ReportFormat.XLSX: (
        "xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ),
    ReportFormat.PDF: ("pdf", "application/pdf"),
}


def may_run_organization_report(user, organization, permission):
    return (
        user.is_authenticated
        and user.is_active
        and organization.is_active
        and TenantMembership.objects.current(timezone.now())
        .filter(tenant_id=organization.tenant_id, user=user)
        .exists()
        and PermissionService.grants(user, organization, permission)
        .filter(site__isnull=True, organization_unit__isnull=True, location__isnull=True)
        .exists()
    )


def validate_parameters(definition, supplied):
    if not isinstance(supplied, dict):
        raise ValueError("Parameters must be an object.")
    fields = {field.key: field for field in definition.parameters.all()}
    values = {**definition.default_parameters, **supplied}
    if values.keys() - fields.keys():
        raise ValueError("Unknown report parameter.")
    checked = {}
    for key, field in fields.items():
        value = values.get(key, field.default_value)
        if value is None:
            if field.is_required:
                raise ValueError(f"Required parameter: {key}")
            continue
        match field.data_type:
            case "STRING":
                valid = isinstance(value, str) and len(value) <= 500
            case "INTEGER":
                valid = type(value) is int and -(2**53) < value < 2**53
            case "BOOLEAN":
                valid = type(value) is bool
            case "DATETIME":
                valid = isinstance(value, str)
                if valid:
                    try:
                        valid = datetime.fromisoformat(value).utcoffset() is not None
                    except ValueError:
                        valid = False
            case _:
                valid = False
        options = field.validation
        if not valid or not isinstance(options, dict) or options.keys() - {"choices"}:
            raise ValueError(f"Invalid or unsupported parameter: {key}")
        if "choices" in options and (
            not isinstance(options["choices"], list) or value not in options["choices"]
        ):
            raise ValueError(f"Parameter outside allowed choices: {key}")
        checked[key] = value
    return checked


def _available_artifacts(organization):
    return ReportArtifact.objects.filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()),
        Q(report_run__definition__organization=organization)
        | Q(report_run__definition__organization__isnull=True),
        report_run__organization=organization,
        report_run__status=ReportRunStatus.SUCCEEDED,
        status="AVAILABLE",
        deleted_at__isnull=True,
    )


def authorize_report_data(user, organization, run):
    from apps.reports.services.scoped_handlers import INTERACTIVE_REPORTS

    if run.trigger_type == "SCHEDULED" and (
        user.is_superuser
        or run.requested_by_id != user.pk
        or not run.definition.is_active
        or run.scheduled_handler_key != run.definition.handler_key
        or not may_run_organization_report(user, organization, "reports.add_reportrun")
        or run.definition.handler_key not in INTERACTIVE_REPORTS
    ):
        raise PermissionDenied("Scheduled report access is unavailable.")
    if handler := INTERACTIVE_REPORTS.get(run.definition.handler_key):
        try:
            handler[0](user, organization, run.parameters)
        except ValueError as exc:
            raise PermissionDenied("Report data scope is unavailable.") from exc


def _private_local_path(organization, run, artifact):
    if run.output_format not in FORMATS:
        raise FileNotFoundError
    extension, content_type = FORMATS[run.output_format]
    filename = f"{run.public_id}.{extension}"
    relative = f"{organization.tenant.public_id}/{filename}"
    if artifact.storage_backend != "LOCAL" or artifact.storage_key != f"reports/{relative}":
        raise FileNotFoundError
    root = Path(settings.REPORT_STORAGE_ROOT).resolve()
    path = root / "reports" / relative
    if path.resolve() != path or not path.is_file():
        raise FileNotFoundError
    return path, filename, content_type


def report_run_status(user, organization, run_id):
    if not may_run_organization_report(user, organization, "reports.add_reportrun"):
        raise PermissionDenied
    run = (
        ReportRun.objects.filter(
            Q(definition__organization=organization) | Q(definition__organization__isnull=True),
            public_id=run_id,
            organization=organization,
            trigger_type__in=("MANUAL", "SCHEDULED"),
            requested_by=user,
        )
        .select_related("definition")
        .get()
    )
    authorize_report_data(user, organization, run)
    artifact_id = None
    if run.status == ReportRunStatus.SUCCEEDED and may_run_organization_report(
        user, organization, "reports.view_reportartifact"
    ):
        artifact = (
            _available_artifacts(organization)
            .filter(report_run=run, storage_backend="LOCAL")
            .order_by("-pk")
            .first()
        )
        if artifact is not None:
            try:
                _private_local_path(organization, run, artifact)
            except FileNotFoundError:
                pass
            else:
                artifact_id = artifact.public_id
    return {
        "id": run.public_id,
        "run_state": run.status,
        "output_format": run.output_format,
        "artifact_id": artifact_id,
    }


def open_artifact(user, organization, artifact_id):
    if not may_run_organization_report(user, organization, "reports.view_reportartifact"):
        raise PermissionDenied
    require_platform_operation(organization.tenant, "report_download")
    artifact = (
        _available_artifacts(organization)
        .filter(public_id=artifact_id)
        .select_related("report_run__definition")
        .first()
    )
    if artifact is None:
        raise FileNotFoundError
    run = artifact.report_run
    authorize_report_data(user, organization, run)
    path, filename, content_type = _private_local_path(organization, run, artifact)
    stream = path.open("rb")
    try:
        AuditWriter.write(
            category="REPORTS",
            action="DOWNLOAD",
            actor_user=user,
            organization=organization,
            object_type="ReportArtifact",
            object_id=str(artifact.public_id),
        )
    except Exception:
        stream.close()
        raise
    return stream, filename, content_type
