from django.contrib import admin
from django.urls import include, path

from licensing import api

urlpatterns = [
    path("admin/", admin.site.urls),
    path("console/", include("licensing.console_urls")),
    path("api/v1/activations/", api.activate, name="activate"),
    path("api/v1/installation/activation-requests/", api.submit_online_activation, name="online_submit"),
    path("api/v1/installation/activation-requests/trust/", api.installation_trust, name="installation_trust"),
    path(
        "api/v1/installation/activation-requests/<uuid:request_id>/",
        api.online_activation_status,
        name="online_status",
    ),
]
