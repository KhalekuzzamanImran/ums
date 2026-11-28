from django.contrib import admin

from .models import CollectionSchedule, PollRun, PollRunAttempt, PollRunMetric

for model in (CollectionSchedule, PollRun, PollRunMetric, PollRunAttempt):
    admin.site.register(model)
