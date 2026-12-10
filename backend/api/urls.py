from django.urls import include, path

urlpatterns = [
    path("v1/", include("api.v1.urls")),
    path("v1/", include("api.v1.operational_inventory")),
    path("v1/", include("api.v1.indicators")),
    path("v1/", include("api.v1.indicator_dashboards")),
    path("v1/", include("api.v1.numeric_alerts")),
    path("v1/", include("api.v1.emissions")),
    path("v1/", include("api.v1.notification_inbox")),
    path("v1/", include("api.v1.work_orders")),
    path("v1/", include("api.v1.analytics_dashboards")),
    path("v1/", include("api.v1.operations_dashboards")),
    path("v1/", include("api.v1.equipment_analytics_dashboards")),
    path("v1/", include("api.v1.workspace_templates")),
    path("v1/", include("api.v1.onboarding")),
    path("v1/", include("api.v1.workspace_editor")),
    path("v1/", include("api.v1.operations_feed")),
    path("v1/", include("api.v1.discovery")),
    path("v1/", include("api.v1.electrical_topology")),
    path("v1/", include("api.v1.tenant_admin")),
    path("v1/", include("api.v1.tenant_invitations")),
]
