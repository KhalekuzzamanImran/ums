import csv
import hashlib
import io
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from apps.reports.models import ReportArtifact, ReportFormat, ReportRunStatus
from django.conf import settings
from django.utils import timezone


@dataclass(frozen=True)
class ReportDataset:
    columns: tuple[str, ...]
    rows: tuple[tuple, ...]


@dataclass(frozen=True)
class ExportResult:
    content: bytes
    extension: str
    content_type: str


class ReportDataSourceRegistry:
    _handlers = {}

    @classmethod
    def register(cls, key, handler):
        cls._handlers[key] = handler

    @classmethod
    def get(cls, key):
        handler = cls._handlers.get(key)
        if handler is None:
            raise LookupError(f"Unknown report handler: {key}")
        return handler


def spreadsheet_safe(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


class CsvExporter:
    @staticmethod
    def export(dataset):
        stream = io.StringIO()
        writer = csv.writer(stream)
        writer.writerow(map(spreadsheet_safe, dataset.columns))
        writer.writerows(map(spreadsheet_safe, row) for row in dataset.rows)
        return ExportResult(stream.getvalue().encode("utf-8"), "csv", "text/csv")


class XlsxExporter:
    @staticmethod
    def export(dataset):
        from openpyxl import Workbook

        workbook = Workbook(write_only=True)
        sheet = workbook.create_sheet("Report")
        sheet.append(list(map(spreadsheet_safe, dataset.columns)))
        for row in dataset.rows:
            sheet.append(list(map(spreadsheet_safe, row)))
        stream = io.BytesIO()
        workbook.save(stream)
        return ExportResult(
            stream.getvalue(),
            "xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )


class PdfExporter:
    @staticmethod
    def export(dataset):
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle

        stream = io.BytesIO()
        doc = SimpleDocTemplate(stream, pagesize=landscape(A4))
        data = [list(dataset.columns)] + [list(map(str, row)) for row in dataset.rows]
        table = Table(data, repeatRows=1)
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                    ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
                    ("FONTSIZE", (0, 0), (-1, -1), 7),
                ]
            )
        )
        doc.build([table])
        return ExportResult(stream.getvalue(), "pdf", "application/pdf")


class ArtifactStorage:
    @staticmethod
    def save(key, content, content_type):
        if settings.OBJECT_STORAGE_BACKEND.lower() == "s3":
            import boto3

            client = boto3.client(
                "s3",
                endpoint_url=settings.OBJECT_STORAGE_ENDPOINT or None,
                aws_access_key_id=settings.OBJECT_STORAGE_ACCESS_KEY or None,
                aws_secret_access_key=settings.OBJECT_STORAGE_SECRET_KEY or None,
                region_name=settings.AWS_REGION,
            )
            client.put_object(
                Bucket=settings.OBJECT_STORAGE_BUCKET,
                Key=key,
                Body=content,
                ContentType=content_type,
            )
            return "S3", settings.OBJECT_STORAGE_BUCKET, key
        root = Path(settings.REPORT_STORAGE_ROOT) / "reports"
        path = root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        # Storage keys are POSIX on every host; readers compare them to "reports/<tenant>/<file>".
        return "LOCAL", "", path.relative_to(settings.REPORT_STORAGE_ROOT).as_posix()


class ReportGenerationService:
    EXPORTERS = {
        ReportFormat.CSV: CsvExporter,
        ReportFormat.XLSX: XlsxExporter,
        ReportFormat.PDF: PdfExporter,
    }

    @classmethod
    def generate(cls, run):
        if run.status == ReportRunStatus.SUCCEEDED:
            return run
        run.status = ReportRunStatus.RUNNING
        run.started_at = timezone.now()
        run.save(update_fields=["status", "started_at", "updated_at"])
        try:
            from apps.reports.services.scoped_handlers import INTERACTIVE_REPORTS

            if scoped_handler := INTERACTIVE_REPORTS.get(run.definition.handler_key):
                dataset = scoped_handler[1](run)
            else:
                handler = ReportDataSourceRegistry.get(run.definition.handler_key)
                dataset = handler(run.organization, run.parameters)
            exporter = cls.EXPORTERS[run.output_format]
            exported = exporter.export(dataset)
            checksum = hashlib.sha256(exported.content).hexdigest()
            file_name = f"{run.public_id}.{exported.extension}"
            backend, bucket, storage_key = ArtifactStorage.save(
                f"{run.organization.tenant.public_id}/{file_name}",
                exported.content,
                exported.content_type,
            )
            expires_at = timezone.now() + timedelta(days=run.definition.retention_days)
            ReportArtifact.objects.create(
                report_run=run,
                file_name=file_name,
                content_type=exported.content_type,
                file_size=len(exported.content),
                checksum_sha256=checksum,
                storage_backend=backend,
                storage_bucket=bucket,
                storage_key=storage_key,
                expires_at=expires_at,
            )
            run.status = ReportRunStatus.SUCCEEDED
            run.row_count = len(dataset.rows)
        except Exception as exc:
            run.status = ReportRunStatus.FAILED
            run.error_code = "REPORT_GENERATION_ERROR"
            run.error_message = str(exc)[:2000]
        run.finished_at = timezone.now()
        run.save(
            update_fields=[
                "status",
                "row_count",
                "error_code",
                "error_message",
                "finished_at",
                "updated_at",
            ]
        )
        return run
