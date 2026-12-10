"""Isolated browser-qualification backend (UI-04).

Runs the local development server against a disposable database on the
qualification PostgreSQL instance. No Redis, broker or outbound delivery: the
cache is process-local, tasks run eagerly and email stays in memory. Release
switches are enabled through environment variables by the launcher, never here.
"""

from .local import *  # noqa: F403

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
OBJECT_STORAGE_BACKEND = "local"
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
TENANT_INVITATION_SYNTHETIC_ALLOWED = True  # isolated qualification only
