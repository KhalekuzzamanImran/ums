from api.release import ReleaseControlledView
from apps.licensing.entitlements import LICENSE_STATES, evaluate_license
from apps.tenancy.models import Tenant
from django.conf import settings
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response


class LicenseStatus(serializers.Serializer):
    tenant_id = serializers.UUIDField()
    license_state = serializers.ChoiceField(choices=LICENSE_STATES)
    vendor_connectivity = serializers.ChoiceField(choices=("UNCONFIGURED", "UNKNOWN"))


class LicenseStatusView(ReleaseControlledView):
    release_setting = "LICENSE_STATUS_API_ENABLED"

    @extend_schema(responses=LicenseStatus)
    def get(self, request, tenant_id):
        if not (request.user.is_active and request.user.is_superuser):
            raise PermissionDenied
        tenant = get_object_or_404(Tenant, public_id=tenant_id)
        evaluation = evaluate_license(tenant)
        return Response(
            {
                "tenant_id": tenant.public_id,
                "license_state": evaluation.status,
                "vendor_connectivity": "UNKNOWN"
                if settings.LICENSE_VENDOR_QUEUE_ENDPOINT
                or (settings.LICENSE_LEGACY_EXCHANGE_ENABLED and settings.LICENSE_VENDOR_ENDPOINT)
                else "UNCONFIGURED",
            },
            headers={"Cache-Control": "private, no-store"},
        )
