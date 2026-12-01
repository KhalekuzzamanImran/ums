"""Disposable backup and recovery qualification (project common-ums-recovery).

Only the database identities below are accepted by scripts/recovery/driver.py.
No broker is started: tasks execute eagerly and caches are process-local.
"""

from .base import *  # noqa: F403

DEBUG = False
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
CELERY_TASK_ALWAYS_EAGER = True
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

QUALIFICATION_DATABASE_HOSTS = {"primary", "restored"}
QUALIFICATION_DATABASE_NAMES = {"common_ums_recovery", "common_ums_recovery_logical"}
