from django.urls import include, path

urlpatterns = [
    path("v1/", include("api.v1.urls")),
    path("v1/", include("api.v1.operational_inventory")),
    path("v1/", include("api.v1.indicators")),
    path("v1/", include("api.v1.indicator_dashboards")),
    path("v1/", include("api.v1.numeric_alerts")),
]
