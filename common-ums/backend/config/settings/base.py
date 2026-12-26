from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parents[2]
PROJECT_DIR = BASE_DIR.parent


def env(name: str, default: str | None = None) -> str:
    value = os.getenv(name, default)
    if value is None:
        raise RuntimeError(f"Required environment variable {name} is missing")
    return value


def env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


def parse_database_url(url: str) -> dict:
    parsed = urlparse(url)
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": parsed.path.lstrip("/"),
        "USER": parsed.username or "",
        "PASSWORD": parsed.password or "",
        "HOST": parsed.hostname or "localhost",
        "PORT": parsed.port or 5432,
        "CONN_MAX_AGE": 60,
        "CONN_HEALTH_CHECKS": True,
    }


SECRET_KEY = env("DJANGO_SECRET_KEY", "unsafe-local-development-key")
DEBUG = env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")

DJANGO_APPS = [
    "config.admin.PlatformAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]
THIRD_PARTY_APPS = [
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "django_filters",
    "drf_spectacular",
    "corsheaders",
]
LOCAL_APPS = [
    "apps.core",
    "apps.common",
    "apps.users",
    "apps.tenancy",
    "apps.capabilities",
    "apps.licensing",
    "apps.edge",
    "apps.workspace",
    "apps.organizations",
    "apps.catalog",
    "apps.credentials",
    "apps.protocols",
    "apps.devices",
    "apps.metrics",
    "apps.configuration",
    "apps.scheduler",
    "apps.telemetry",
    "apps.business",
    "apps.alerts",
    "apps.notifications",
    "apps.maintenance",
    "apps.reports",
    "apps.audit",
]
INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.audit.middleware.AuditContextMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

DATABASES = {
    "default": parse_database_url(
        env("DATABASE_URL", "postgresql://debonair:debonair@localhost:5432/debonair")
    )
}

AUTH_USER_MODEL = "users.User"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"
LANGUAGE_CODE = "en-us"

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
REPORT_STORAGE_ROOT = Path(env("REPORT_STORAGE_ROOT", str(BASE_DIR / "report-artifacts")))

CORS_ALLOWED_ORIGINS = env_list("DJANGO_CORS_ALLOWED_ORIGINS")

ALERT_API_ENABLED = env_bool("ALERT_API_ENABLED", False)
ALERT_MONITORING_ENABLED = env_bool("ALERT_MONITORING_ENABLED", False)
ESG_API_ENABLED = env_bool("ESG_API_ENABLED", False)
ESG_SCHEDULING_ENABLED = env_bool("ESG_SCHEDULING_ENABLED", False)
NOTIFICATION_API_ENABLED = env_bool("NOTIFICATION_API_ENABLED", False)
NOTIFICATION_SMTP_ENABLED = env_bool("NOTIFICATION_SMTP_ENABLED", False)
MAINTENANCE_API_ENABLED = env_bool("MAINTENANCE_API_ENABLED", False)
MAINTENANCE_SCHEDULING_ENABLED = env_bool("MAINTENANCE_SCHEDULING_ENABLED", False)
NOTIFICATION_DELIVERY_ENABLED = env_bool("NOTIFICATION_DELIVERY_ENABLED", False)
NOTIFICATION_ROUTING_ENABLED = env_bool("NOTIFICATION_ROUTING_ENABLED", False)
EDGE_API_ENABLED = env_bool("EDGE_API_ENABLED", False)
EDGE_MULTI_CONTROLLER_ENABLED = env_bool("EDGE_MULTI_CONTROLLER_ENABLED", False)
# Modbus, SNMP and MQTT endpoint assignments for multi-controller collectors (candidate).
EDGE_PROTOCOL_ASSIGNMENTS_ENABLED = env_bool("EDGE_PROTOCOL_ASSIGNMENTS_ENABLED", False)
BMS_TELEMETRY_API_ENABLED = env_bool("BMS_TELEMETRY_API_ENABLED", False)
WORKSPACE_API_ENABLED = env_bool("WORKSPACE_API_ENABLED", False)
# Additive identity-scoped tenant discovery for the platform frontend.
TENANT_DISCOVERY_API_ENABLED = env_bool("TENANT_DISCOVERY_API_ENABLED", False)
# Platform-superuser workspace draft/publication API for the dashboard editor.
WORKSPACE_EDITOR_API_ENABLED = env_bool("WORKSPACE_EDITOR_API_ENABLED", False)
# Organization-wide alarm and work-order feeds for operations screens (UI-07).
OPERATIONS_FEED_API_ENABLED = env_bool("OPERATIONS_FEED_API_ENABLED", False)
# Workspace, measurement, report-definition and search discovery for the frontend.
DISCOVERY_API_ENABLED = env_bool("DISCOVERY_API_ENABLED", False)

# Configured per-site electrical topology (read for granted users, configured by platform admins).
ELECTRICAL_TOPOLOGY_API_ENABLED = env_bool("ELECTRICAL_TOPOLOGY_API_ENABLED", False)

# Organization administration (roles, memberships, audit, settings) for tenant administrators.
TENANT_ADMIN_API_ENABLED = env_bool("TENANT_ADMIN_API_ENABLED", False)
TENANT_ENTITLEMENTS_API_ENABLED = env_bool("TENANT_ENTITLEMENTS_API_ENABLED", False)
# Tenant user provisioning by invitation (owner-approved policy, 2026-12-07).
TENANT_INVITATIONS_API_ENABLED = env_bool("TENANT_INVITATIONS_API_ENABLED", False)
TENANT_INVITATION_TTL_HOURS = int(env("TENANT_INVITATION_TTL_HOURS", "24"))
# none (refuse), manual (explicitly authorized offline hand-over) or synthetic (tests).
TENANT_INVITATION_DELIVERY = env("TENANT_INVITATION_DELIVERY", "none")
TENANT_INVITATION_SYNTHETIC_ALLOWED = False
TENANT_INVITATION_ACCEPT_URL = env("TENANT_INVITATION_ACCEPT_URL", "https://localhost/activate")
REPORT_API_ENABLED = env_bool("REPORT_API_ENABLED", False)
LICENSE_STATUS_API_ENABLED = env_bool("LICENSE_STATUS_API_ENABLED", False)
UTILITY_ANALYTICS_API_ENABLED = env_bool("UTILITY_ANALYTICS_API_ENABLED", False)
EQUIPMENT_API_ENABLED = env_bool("EQUIPMENT_API_ENABLED", False)

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework_simplejwt.authentication.JWTAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "api.ordering.StableOrderingFilter",
    ],
    "DEFAULT_PAGINATION_CLASS": "api.pagination.StandardPagination",
    "PAGE_SIZE": 50,
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "api.exceptions.api_exception_handler",
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {"anon": "30/min", "user": "300/min", "login": "10/min"},
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=15),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Debonair Utility Management API",
    "DESCRIPTION": "Multi-tenant utility/DCIM telemetry platform",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "ENUM_NAME_OVERRIDES": {
        "EdgeAssignmentProtocolEnum": "api.v1.bms.EDGE_ASSIGNMENT_PROTOCOLS",
        "ProtocolEnum": "api.v1.catalog.serializers.V1_PROTOCOL_CHOICES",
        "ActionEnum": ("acknowledge", "resolve"),
        "MeasurementFreshnessStatus": "apps.telemetry.services.freshness.FRESHNESS_STATUSES",
        "KindEnum": ("NUMERIC", "STATE"),
        "WidgetDisplayFormat": ("number", "percent", "duration", "state"),
        "WidgetThresholdLevel": ("warning", "critical"),
        "EquipmentAnalyticsWidgetKind": (
            "apps.workspace.equipment_analytics_dashboards.WIDGET_KINDS"
        ),
        "StatusEnum": "apps.devices.models.DeviceStatus",
        "InvitationStatusEnum": "api.v1.tenant_invitations.STATES",
    },
}

EMAIL_HOST = env("EMAIL_HOST", "localhost")
EMAIL_PORT = int(env("EMAIL_PORT", "587"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", False)
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", False)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "notifications@localhost")

REDIS_BROKER_URL = env("REDIS_BROKER_URL", "redis://localhost:6379/0")
REDIS_CACHE_URL = env("REDIS_CACHE_URL", "redis://localhost:6379/1")
EDGE_INGESTION_REDIS_URL = env("EDGE_INGESTION_REDIS_URL", REDIS_CACHE_URL)
EDGE_INGESTION_LIMITS = (
    int(env("EDGE_INGESTION_REQUESTS_PER_MINUTE", "30")),
    int(env("EDGE_INGESTION_COLLECTOR_OBSERVATIONS_PER_MINUTE", "15000")),
    int(env("EDGE_INGESTION_TENANT_OBSERVATIONS_PER_MINUTE", "75000")),
    int(env("EDGE_INGESTION_CONCURRENCY", "2")),
)
CELERY_BROKER_URL = REDIS_BROKER_URL
CELERY_RESULT_BACKEND = env("CELERY_RESULT_BACKEND", "redis://localhost:6379/2")
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_TASK_TRACK_STARTED = True
# Collector packages are not Django apps, so autodiscovery misses them. Without these
# imports a dedicated collector worker discards poll messages as unregistered tasks.
CELERY_IMPORTS = ("collectors.snmp.tasks", "collectors.modbus.tasks")
CELERY_TASK_ROUTES = {
    "apps.scheduler.tasks.*": {"queue": "scheduler"},
    "collectors.snmp.*": {"queue": "collector.snmp"},
    "collectors.modbus.*": {"queue": "collector.modbus"},
    "apps.telemetry.tasks.*": {"queue": "telemetry"},
    "apps.business.tasks.*": {"queue": "business"},
    "apps.alerts.tasks.*": {"queue": "operations"},
    "apps.notifications.tasks.*": {"queue": "notifications"},
    "apps.maintenance.tasks.*": {"queue": "operations"},
    "apps.reports.tasks.*": {"queue": "reports"},
}
CELERY_BEAT_SCHEDULE = {
    "scheduler-dispatch": {"task": "apps.scheduler.tasks.dispatch_due_schedules", "schedule": 1.0},
    "stale-poll-runs": {"task": "apps.scheduler.tasks.recover_stale_runs", "schedule": 60.0},
    "alert-monitors": {"task": "apps.alerts.tasks.dispatch_measurement_monitors", "schedule": 15.0},
    "derived-alerts": {
        "task": "apps.alerts.tasks.dispatch_derived_indicator_alerts",
        "schedule": 15.0,
    },
    "notification-routing": {
        "task": "apps.notifications.tasks.route_recent_occurrences",
        "schedule": 5.0,
    },
    "notification-dispatch": {"task": "apps.notifications.tasks.dispatch_pending", "schedule": 5.0},
    "report-dispatch": {"task": "apps.reports.tasks.dispatch_due_reports", "schedule": 60.0},
    "maintenance-due": {
        "task": "apps.maintenance.tasks.dispatch_due_maintenance",
        "schedule": 60.0,
    },
}

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_CACHE_URL,
        "KEY_PREFIX": "debonair",
        "TIMEOUT": 300,
    }
}

LICENSE_VERIFICATION_KEYS = env("LICENSE_VERIFICATION_KEYS", "{}")
LICENSE_TRUST_ROOT_KEYS = env("LICENSE_TRUST_ROOT_KEYS", "{}")
# Approved engineering default (7 days); the production commercial value is operational.
LICENSE_EXPIRY_GRACE_DAYS = max(0, int(env("LICENSE_EXPIRY_GRACE_DAYS", "7")))
# Deprecated: the unauthenticated bare exchange behind `license_exchange --sync`. No
# vendor authority serves it; it is refused unless explicitly re-enabled.
LICENSE_VENDOR_ENDPOINT = env("LICENSE_VENDOR_ENDPOINT", "")
LICENSE_LEGACY_EXCHANGE_ENABLED = env_bool("LICENSE_LEGACY_EXCHANGE_ENABLED", False)
# Vendor online activation queue (ums-license-server LIC-A07). The installation
# credential is read from a file mounted by the deployment; an optional CA file adds
# a private trust anchor while hostname and certificate verification stay on.
LICENSE_VENDOR_QUEUE_ENDPOINT = env("LICENSE_VENDOR_QUEUE_ENDPOINT", "")
LICENSE_VENDOR_CREDENTIAL_FILE = env("LICENSE_VENDOR_CREDENTIAL_FILE", "")
LICENSE_VENDOR_CA_FILE = env("LICENSE_VENDOR_CA_FILE", "")
OBJECT_STORAGE_BACKEND = os.getenv("OBJECT_STORAGE_BACKEND", "local")
OBJECT_STORAGE_BUCKET = os.getenv("OBJECT_STORAGE_BUCKET", "debonair-reports")
OBJECT_STORAGE_ENDPOINT = os.getenv("OBJECT_STORAGE_ENDPOINT", "")
OBJECT_STORAGE_ACCESS_KEY = os.getenv("OBJECT_STORAGE_ACCESS_KEY", "")
OBJECT_STORAGE_SECRET_KEY = os.getenv("OBJECT_STORAGE_SECRET_KEY", "")
AWS_REGION = os.getenv("AWS_REGION", "us-east-1")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"json": {"()": "libs.logging.JsonFormatter"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "json"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
