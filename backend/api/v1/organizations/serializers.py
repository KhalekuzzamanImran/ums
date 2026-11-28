from apps.organizations.models import (
    Location,
    Organization,
    OrganizationUnit,
    OrganizationUnitType,
    Site,
)
from rest_framework import serializers


class OrganizationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Organization
        fields = ("public_id", "code", "name", "description", "timezone", "is_active")
        read_only_fields = ("public_id",)


class OrganizationUnitSerializer(serializers.ModelSerializer):
    parent_unit_id = serializers.UUIDField(required=False, allow_null=True, write_only=True)
    parent = serializers.UUIDField(source="parent_unit.public_id", read_only=True)

    class Meta:
        model = OrganizationUnit
        fields = (
            "public_id",
            "parent",
            "parent_unit_id",
            "type",
            "code",
            "name",
            "description",
            "is_active",
        )
        read_only_fields = ("public_id", "parent")

    def validate(self, attrs):
        request = self.context["request"]
        parent_id = attrs.pop("parent_unit_id", None)
        parent = None
        if parent_id:
            parent = OrganizationUnit.objects.filter(
                public_id=parent_id, organization=request.organization, is_active=True
            ).first()
            if parent is None:
                raise serializers.ValidationError({"parent_unit_id": "Invalid parent unit."})
        attrs["parent_unit"] = parent
        return attrs


class SiteSerializer(serializers.ModelSerializer):
    concern_id = serializers.UUIDField(write_only=True)
    concern = serializers.UUIDField(source="concern.public_id", read_only=True)

    class Meta:
        model = Site
        fields = (
            "public_id",
            "concern",
            "concern_id",
            "code",
            "name",
            "description",
            "timezone",
            "address",
            "latitude",
            "longitude",
            "is_active",
        )
        read_only_fields = ("public_id", "concern")

    def validate(self, attrs):
        request = self.context["request"]
        concern_id = attrs.pop("concern_id")
        concern = OrganizationUnit.objects.filter(
            public_id=concern_id,
            organization=request.organization,
            type=OrganizationUnitType.CONCERN,
            is_active=True,
        ).first()
        if concern is None:
            raise serializers.ValidationError({"concern_id": "Invalid concern."})
        attrs["concern"] = concern
        return attrs


class LocationSerializer(serializers.ModelSerializer):
    site_id = serializers.UUIDField(write_only=True)
    site = serializers.UUIDField(source="site.public_id", read_only=True)
    parent_location_id = serializers.UUIDField(required=False, allow_null=True, write_only=True)
    parent_location = serializers.UUIDField(source="parent_location.public_id", read_only=True)

    class Meta:
        model = Location
        fields = (
            "public_id",
            "site",
            "site_id",
            "parent_location",
            "parent_location_id",
            "code",
            "name",
            "description",
            "location_type",
            "is_active",
        )
        read_only_fields = ("public_id", "site", "parent_location")

    def validate(self, attrs):
        request = self.context["request"]
        site_id = attrs.pop("site_id")
        site = Site.objects.filter(
            public_id=site_id, organization=request.organization, is_active=True
        ).first()
        if site is None:
            raise serializers.ValidationError({"site_id": "Invalid site."})
        allowed = (
            request.membership_queryset.filter(site__isnull=True).exists()
            or request.membership_queryset.filter(site=site).exists()
        )
        if not allowed:
            raise serializers.ValidationError({"site_id": "Invalid site."})
        parent_id = attrs.pop("parent_location_id", None)
        parent = None
        if parent_id:
            parent = Location.objects.filter(public_id=parent_id, site=site, is_active=True).first()
            if parent is None:
                raise serializers.ValidationError(
                    {"parent_location_id": "Invalid parent location."}
                )
        attrs.update(site=site, parent_location=parent)
        return attrs
