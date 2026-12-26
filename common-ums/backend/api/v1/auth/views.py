from api.release import ReleaseControlledView
from apps.tenancy.models import TenantMembership
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from .serializers import (
    AccessibleTenantsSerializer,
    CurrentUserSerializer,
    LoginSerializer,
    LogoutSerializer,
)

TENANT_DISCOVERY_LIMIT = 200


class LoginView(TokenObtainPairView):
    permission_classes = [AllowAny]
    serializer_class = LoginSerializer
    throttle_scope = "login"


class RefreshView(TokenRefreshView):
    permission_classes = [AllowAny]


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(request=LogoutSerializer, responses={204: None})
    def post(self, request):
        serializer = LogoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        RefreshToken(serializer.validated_data["refresh"]).blacklist()
        return Response(status=204)


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses=CurrentUserSerializer)
    def get(self, request):
        return Response(CurrentUserSerializer(request.user).data)


class MyTenantsView(ReleaseControlledView):
    """List the tenants the authenticated identity can currently select.

    Discovery uses exactly the membership rule that ``resolve_tenant`` enforces
    for every tenant-scoped request (active user, active tenant, active
    membership inside its validity window), so a listed tenant is selectable
    and an unlisted one is denied. No tenant header is required. Listing a
    tenant grants nothing: each later request is re-authorized by tenant,
    organization and resource grants. Platform administrators follow the same
    rule because tenant-scoped APIs give them no implicit tenant access.
    """

    release_setting = "TENANT_DISCOVERY_API_ENABLED"
    permission_classes = [IsAuthenticated]

    @extend_schema(responses=AccessibleTenantsSerializer)
    def get(self, request):
        if not request.user.is_active:
            return Response({"tenants": [], "truncated": False})
        rows = list(
            TenantMembership.objects.current(timezone.now())
            .filter(user=request.user)
            .order_by("tenant__name", "tenant__pk")
            .values("tenant__public_id", "tenant__code", "tenant__name")[
                : TENANT_DISCOVERY_LIMIT + 1
            ]
        )
        tenants = [
            {
                "public_id": row["tenant__public_id"],
                "code": row["tenant__code"],
                "name": row["tenant__name"],
            }
            for row in rows[:TENANT_DISCOVERY_LIMIT]
        ]
        return Response(
            {"tenants": tenants, "truncated": len(rows) > TENANT_DISCOVERY_LIMIT},
            headers={"Cache-Control": "no-store"},
        )
