from django.contrib import admin
from django.urls import path

from licensing import api

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/activations/", api.activate, name="activate"),
]
