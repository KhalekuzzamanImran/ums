from api.permissions import allows_target
from apps.catalog.models import DeviceModel
from apps.devices.models import Device
from apps.organizations.models import Location, Site
from django.core.exceptions import ValidationError as ModelValidationError
from rest_framework import serializers


class DeviceReadSerializer(serializers.ModelSerializer):
    site_name = serializers.CharField(source="site.name", read_only=True)
    location_name = serializers.CharField(source="location.name", read_only=True)
    model_name = serializers.CharField(source="device_model.name", read_only=True)

    class Meta:
        model = Device
        fields = (
            "public_id",
            "code",
            "name",
            "hostname",
            "serial_number",
            "asset_tag",
            "status",
            "is_active",
            "site",
            "site_name",
            "location",
            "location_name",
            "device_model",
            "model_name",
            "installed_at",
            "last_seen_at",
            "metadata",
        )


class DeviceWriteSerializer(serializers.ModelSerializer):
    site_id = serializers.UUIDField(write_only=True)
    location_id = serializers.UUIDField(write_only=True, required=False, allow_null=True)
    device_model_id = serializers.UUIDField(write_only=True)

    class Meta:
        model = Device
        fields = (
            "code",
            "name",
            "hostname",
            "serial_number",
            "asset_tag",
            "status",
            "is_active",
            "site_id",
            "location_id",
            "device_model_id",
            "installed_at",
            "metadata",
        )

    def save(self, **kwargs):
        try:
            return super().save(**kwargs)
        except ModelValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "error_dict") else exc.messages
            raise serializers.ValidationError(detail) from exc

    def validate(self, attrs):
        request = self.context["request"]
        site_id = attrs.pop("site_id", None)
        site = self.instance.site if site_id is None and self.instance else None
        if site_id is not None:
            site = Site.objects.filter(
                public_id=site_id, organization=request.organization, is_active=True
            ).first()
        if site is None:
            raise serializers.ValidationError({"site_id": "Invalid or inaccessible site."})
        if self.instance and self.instance.site_id != site.pk:
            raise serializers.ValidationError({"site_id": "Device site cannot be changed."})
        location = self.instance.location if self.instance else None
        if "location_id" in attrs:
            location_id = attrs.pop("location_id")
            location = None
            if location_id is not None:
                location = Location.objects.filter(
                    public_id=location_id, site=site, is_active=True
                ).first()
                if location is None:
                    raise serializers.ValidationError({"location_id": "Invalid location for site."})
        if (location and location.site_id != site.pk) or not allows_target(
            request, site=site.pk, location=location.pk if location else None
        ):
            raise serializers.ValidationError({"location_id": "Invalid or inaccessible target."})
        model_id = attrs.pop("device_model_id", None)
        if model_id is not None:
            model = DeviceModel.objects.filter(public_id=model_id, is_active=True).first()
            if model is None:
                raise serializers.ValidationError({"device_model_id": "Invalid device model."})
            attrs["device_model"] = model
        attrs.update(site=site, location=location, organization=request.organization)
        return attrs
