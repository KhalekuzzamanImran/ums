from django.contrib.auth import views as auth_views
from django.urls import path

from . import console

app_name = "console"

urlpatterns = [
    path("login/", auth_views.LoginView.as_view(template_name="console/login.html"), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("", console.home, name="home"),
    path("customers/", console.customers, name="customers"),
    path("customers/new/", console.customer_create, name="customer_create"),
    path("customers/<int:pk>/", console.customer, name="customer"),
    path("customers/<int:pk>/edit/", console.customer_edit, name="customer_edit"),
    path("customers/<int:customer_pk>/installations/new/", console.installation_create, name="installation_create"),
    path("installations/<int:pk>/", console.installation, name="installation"),
    path("installations/<int:pk>/edit/", console.installation_edit, name="installation_edit"),
    path("installations/<int:pk>/credentials/", console.installation_credential_create, name="installation_credential"),
    path(
        "installation-credentials/<int:pk>/revoke/",
        console.installation_credential_revoke,
        name="installation_credential_revoke",
    ),
    path("catalog/", console.catalog, name="catalog"),
    path("catalog/<str:kind>/<int:pk>/toggle/", console.catalog_toggle, name="catalog_toggle"),
    path("plans/", console.plans, name="plans"),
    path("plans/new/", console.plan_edit, name="plan_create"),
    path("plans/<int:pk>/", console.plan_edit, name="plan_edit"),
    path("licenses/", console.licenses, name="licenses"),
    path("licenses/<int:pk>/", console.license_detail, name="license"),
    path("licenses/<int:pk>/export/", console.license_export, name="license_export"),
    path("licenses/<int:pk>/trust/", console.license_trust, name="license_trust"),
    path("activate/", console.activate, name="activate"),
    path("activations/", console.activations, name="activations"),
    path("online/", console.online_requests, name="online"),
    path("online/<int:pk>/", console.online_review, name="online_review"),
    path("keys/", console.signing_keys, name="keys"),
    path("credentials/", console.credentials, name="credentials"),
    path("credentials/new/", console.credential_create, name="credential_create"),
    path("credentials/<int:pk>/revoke/", console.credential_revoke, name="credential_revoke"),
    path("audit/", console.audit_log, name="audit"),
]
