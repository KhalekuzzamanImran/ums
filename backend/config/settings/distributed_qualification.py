"""Disposable distributed worker qualification.

Production Celery semantics are kept (late acknowledgment, reject on worker
loss, prefetch of one, broker visibility defaults) so that qualification
measures the configured behavior. Only the disposable identities below and
an explicit opt-out of eager execution differ from the base settings.
"""

from .base import *  # noqa: F403

DEBUG = False
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
CELERY_TASK_ALWAYS_EAGER = False
CELERY_BEAT_SCHEDULE_FILENAME = "/tmp/celerybeat-schedule"  # noqa: S108 - disposable container

# The orchestrator refuses to run unless these identities match.
QUALIFICATION_DATABASE_NAME = "common_ums_distributed"
QUALIFICATION_BROKER_HOST = "redis"
