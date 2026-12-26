from apps.capabilities.services import configure_tenant
from apps.tenancy.models import Tenant
from django.core.exceptions import ValidationError as ModelValidationError
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView


class CapabilityConfiguration(serializers.Serializer):
    modules = serializers.ListField(child=serializers.CharField(max_length=100), max_length=256)
    features = serializers.ListField(child=serializers.CharField(max_length=100), max_length=512)


class CapabilityConfigurationView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(request=CapabilityConfiguration, responses=CapabilityConfiguration)
    def put(self, request, tenant_id):
        if not (request.user.is_active and request.user.is_superuser):
            raise PermissionDenied
        serializer = CapabilityConfiguration(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            configuration = configure_tenant(
                tenant_id, actor=request.user, **serializer.validated_data
            )
        except Tenant.DoesNotExist as exc:
            raise NotFound from exc
        except (ModelValidationError, ValueError) as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return Response({"modules": configuration.modules, "features": configuration.features})
