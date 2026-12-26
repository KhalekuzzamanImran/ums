from django.contrib import admin

from .models import ReportArtifact, ReportDefinition, ReportParameter, ReportRun, ReportSchedule

for model in (ReportDefinition, ReportParameter, ReportSchedule, ReportRun, ReportArtifact):
    admin.site.register(model)
