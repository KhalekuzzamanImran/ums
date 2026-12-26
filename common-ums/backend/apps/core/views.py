import os

from django.core.cache import cache
from django.db import connection
from django.http import HttpResponse, JsonResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest


def live(request):
    return JsonResponse({"status": "ok"})


def ready(request):
    checks = {"database": False, "cache": False}
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        checks["database"] = True
    except Exception:
        checks["database"] = False
    try:
        cache.set("health:ready", "ok", timeout=10)
        checks["cache"] = cache.get("health:ready") == "ok"
    except Exception:
        checks["cache"] = False
    ok = all(checks.values())
    return JsonResponse(
        {"status": "ready" if ok else "not_ready", "checks": checks}, status=200 if ok else 503
    )


def version(request):
    return JsonResponse(
        {
            "version": os.getenv("RELEASE_VERSION", "dev"),
            "commit": os.getenv("RELEASE_COMMIT", "unknown"),
        }
    )


def metrics(request):
    return HttpResponse(generate_latest(), content_type=CONTENT_TYPE_LATEST)
