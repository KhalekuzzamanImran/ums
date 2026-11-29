from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from apps.notifications.models import NotificationDelivery
from apps.notifications.services.reliable_delivery import delivery_ownership
from apps.notifications.services.routing import recipient_address
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.urls import path
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response


class InboxItem(serializers.Serializer):
    id = serializers.UUIDField(source="public_id")
    alert = serializers.UUIDField(source="alert.public_id")
    event = serializers.CharField(source="event_type")
    subject = serializers.CharField()
    body = serializers.CharField()
    read_at = serializers.DateTimeField(allow_null=True)
    accepted_at = serializers.DateTimeField(source="sent_at")


class InboxResult(serializers.Serializer):
    results = InboxItem(many=True)
    truncated = serializers.BooleanField()


def _inbox(user, organization, site, location):
    rows = NotificationDelivery.objects.filter(
        delivery_ownership(),
        recipient_user=user,
        alert__organization=organization,
        status="SENT",
        channel__channel_type="WEB",
    ).select_related(
        "recipient_user",
        "channel",
        "alert__organization__tenant",
        "alert__device__site",
        "alert__device__location",
        "alert__rule",
    )
    if site:
        rows = rows.filter(alert__site=site)
    if location:
        rows = rows.filter(alert__device__location=location)
    return rows


class InboxView(ReleaseControlledView):
    release_setting = "NOTIFICATION_API_ENABLED"

    @extend_schema(responses=InboxResult)
    def get(self, request):
        org, site = resolve_organization_scope(request)
        rows = list(
            _inbox(request.user, org, site, request.location_context).order_by("-sent_at", "-pk")[
                :101
            ]
        )
        visible = []
        for row in rows[:100]:
            try:
                recipient_address(row)
            except PermissionDenied:
                continue
            visible.append(row)
        return Response(InboxResult({"results": visible, "truncated": len(rows) > 100}).data)


class InboxReadView(ReleaseControlledView):
    release_setting = "NOTIFICATION_API_ENABLED"

    @extend_schema(request=None, responses=InboxItem)
    @transaction.atomic
    def post(self, request, delivery_id):
        org, site = resolve_organization_scope(request)
        row = get_object_or_404(
            _inbox(request.user, org, site, request.location_context).select_for_update(
                of=("self",)
            ),
            public_id=delivery_id,
        )
        try:
            recipient_address(row)
        except PermissionDenied as exc:
            raise NotFound from exc
        if row.read_at is None:
            row.read_at = timezone.now()
            row.save(update_fields=["read_at", "updated_at"])
        return Response(InboxItem(row).data)


urlpatterns = [
    path("notifications/inbox/", InboxView.as_view(), name="notification-inbox"),
    path(
        "notifications/inbox/<uuid:delivery_id>/read/",
        InboxReadView.as_view(),
        name="notification-inbox-read",
    ),
]
