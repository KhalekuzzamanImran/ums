from api.bounded_json import BoundedJSONParser
from api.organization_scope import resolve_organization_scope
from api.release import ReleaseControlledView
from api.v1.utility_analytics import AwareDateTime
from apps.configuration.models import EquipmentAsset
from apps.devices.protocol_setup import commissioning_scope
from apps.maintenance.models import WorkOrder, WorkOrderPriority
from apps.maintenance.services.orders import (
    InvalidTransition,
    authorize_asset,
    change_work_order,
    create_corrective_order,
    read_work_order,
)
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.shortcuts import get_object_or_404
from django.urls import path
from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.exceptions import APIException, NotFound
from rest_framework.response import Response


class WorkOrderConflict(APIException):
    status_code = 409
    default_code = "invalid_work_order_transition"


class WorkOrderSummary(serializers.Serializer):
    id = serializers.UUIDField(source="public_id")
    asset = serializers.UUIDField(source="asset.public_id")
    plan = serializers.UUIDField(source="plan.public_id", allow_null=True)
    assignee = serializers.UUIDField(source="assignee.public_id", allow_null=True)
    title = serializers.CharField()
    priority = serializers.CharField()
    status = serializers.CharField()
    due_at = serializers.DateTimeField()


class WorkOrderTaskResult(serializers.Serializer):
    id = serializers.UUIDField(source="public_id")
    number = serializers.IntegerField()
    label = serializers.CharField()
    completed_at = serializers.DateTimeField(allow_null=True)


class WorkOrderLogResult(serializers.Serializer):
    actor = serializers.UUIDField(source="actor.public_id", allow_null=True)
    action = serializers.CharField()
    detail = serializers.CharField()
    at = serializers.DateTimeField(source="created_at")


class WorkOrderDetail(WorkOrderSummary):
    tasks = serializers.SerializerMethodField()
    logs = serializers.SerializerMethodField()
    window = serializers.UUIDField(source="maintenance_window.public_id", allow_null=True)

    @extend_schema_field(WorkOrderTaskResult(many=True))
    def get_tasks(self, order) -> list:
        return WorkOrderTaskResult(order.tasks.order_by("number")[:20], many=True).data

    @extend_schema_field(WorkOrderLogResult(many=True))
    def get_logs(self, order) -> list:
        return WorkOrderLogResult(
            order.logs.select_related("actor").order_by("-pk")[:100], many=True
        ).data


class WorkOrderList(serializers.Serializer):
    results = WorkOrderSummary(many=True)
    truncated = serializers.BooleanField()


class WorkOrderQuery(serializers.Serializer):
    asset = serializers.UUIDField()


class WorkOrderCreate(WorkOrderQuery):
    title = serializers.CharField(max_length=180)
    priority = serializers.ChoiceField(choices=WorkOrderPriority.values)
    due_at = AwareDateTime()


class WorkOrderAction(serializers.Serializer):
    action = serializers.ChoiceField(
        choices=(
            "assign",
            "start",
            "complete_task",
            "finish",
            "cancel",
            "schedule_window",
            "log",
        )
    )
    assignee = serializers.UUIDField(required=False)
    task = serializers.UUIDField(required=False)
    start = AwareDateTime(required=False)
    end = AwareDateTime(required=False)
    note = serializers.CharField(required=False, max_length=1000)

    def validate(self, attrs):
        action = attrs["action"]
        expected = {
            "assign": {"assignee"},
            "complete_task": {"task"},
            "schedule_window": {"start", "end"},
        }
        if set(attrs) - {"action", "note"} != expected.get(action, set()):
            raise serializers.ValidationError("Action parameters do not match the selected action.")
        return attrs


class WorkOrderView(ReleaseControlledView):
    release_setting = "MAINTENANCE_API_ENABLED"
    parser_classes = (BoundedJSONParser,)

    @extend_schema(
        operation_id="v1_maintenance_work_orders_list",
        parameters=[WorkOrderQuery],
        responses=WorkOrderList,
    )
    def get(self, request):
        org, site = resolve_organization_scope(request)
        query = WorkOrderQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        asset = get_object_or_404(
            EquipmentAsset, public_id=query.validated_data["asset"], device__organization=org
        )
        try:
            authorize_asset(
                request.user,
                org,
                asset,
                site=site,
                location=request.location_context,
                permission="maintenance.view_workorder",
            )
        except PermissionDenied as exc:
            raise NotFound from exc
        rows = list(
            WorkOrder.objects.filter(
                asset=asset,
                organization=org,
                scope=commissioning_scope(asset.device),
            )
            .select_related("asset", "plan", "assignee")
            .order_by("-due_at", "-pk")[:101]
        )
        return Response(WorkOrderList({"results": rows[:100], "truncated": len(rows) > 100}).data)

    @extend_schema(
        operation_id="v1_maintenance_work_orders_create",
        request=WorkOrderCreate,
        responses={201: WorkOrderDetail},
    )
    def post(self, request):
        org, site = resolve_organization_scope(request)
        body = WorkOrderCreate(data=request.data)
        body.is_valid(raise_exception=True)
        values = dict(body.validated_data)
        asset_id = values.pop("asset")
        try:
            result = create_corrective_order(
                request.user,
                org,
                asset_id=asset_id,
                site=site,
                location=request.location_context,
                **values,
            )
        except (ObjectDoesNotExist, PermissionDenied) as exc:
            raise NotFound from exc
        return Response(WorkOrderDetail(result).data, status=201)


class WorkOrderDetailView(ReleaseControlledView):
    release_setting = "MAINTENANCE_API_ENABLED"
    parser_classes = (BoundedJSONParser,)

    @extend_schema(operation_id="v1_maintenance_work_order_retrieve", responses=WorkOrderDetail)
    def get(self, request, order_id):
        org, site = resolve_organization_scope(request)
        try:
            result = read_work_order(
                request.user, org, order_id, site=site, location=request.location_context
            )
        except (ObjectDoesNotExist, PermissionDenied) as exc:
            raise NotFound from exc
        return Response(WorkOrderDetail(result).data)

    @extend_schema(
        operation_id="v1_maintenance_work_order_transition",
        request=WorkOrderAction,
        responses={
            200: WorkOrderDetail,
            409: OpenApiResponse(description="Invalid work order action."),
        },
    )
    def post(self, request, order_id):
        org, site = resolve_organization_scope(request)
        body = WorkOrderAction(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            result = change_work_order(
                request.user,
                org,
                order_id,
                site=site,
                location=request.location_context,
                **body.validated_data,
            )
        except (ObjectDoesNotExist, PermissionDenied) as exc:
            raise NotFound from exc
        except InvalidTransition as exc:
            raise WorkOrderConflict(str(exc)) from exc
        return Response(WorkOrderDetail(result).data)


urlpatterns = [
    path("maintenance/work-orders/", WorkOrderView.as_view(), name="work-orders"),
    path(
        "maintenance/work-orders/<uuid:order_id>/", WorkOrderDetailView.as_view(), name="work-order"
    ),
]
