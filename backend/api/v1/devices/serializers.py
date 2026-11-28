from apps.catalog.models import DeviceModel
from apps.devices.models import Device
from apps.organizations.models import Location, Site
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

    def validate(self, attrs):
        request = self.context["request"]
        site = Site.objects.filter(
            public_id=attrs.pop("site_id"), organization=request.organization, is_active=True
        ).first()
        if site is None:
            raise serializers.ValidationError({"site_id": "Invalid or inaccessible site."})
        allowed = (
            request.membership_queryset.filter(site__isnull=True).exists()
            or request.membership_queryset.filter(site=site).exists()
        )
        if not allowed:
            raise serializers.ValidationError({"site_id": "Invalid or inaccessible site."})
        location_id = attrs.pop("location_id", None)
        location = None
        if location_id:
            location = Location.objects.filter(
                public_id=location_id, site=site, is_active=True
            ).first()
            if location is None:
                raise serializers.ValidationError({"location_id": "Invalid location for site."})
        model = DeviceModel.objects.filter(
            public_id=attrs.pop("device_model_id"), is_active=True
        ).first()
        if model is None:
            raise serializers.ValidationError({"device_model_id": "Invalid device model."})
        attrs.update(
            site=site, location=location, device_model=model, organization=request.organization
        )
        return attrs
