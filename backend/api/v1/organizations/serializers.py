from api.permissions import allows_target
from apps.organizations.models import (
    Location,
    Organization,
    OrganizationUnit,
    OrganizationUnitType,
    Site,
)
from django.core.exceptions import ValidationError as ModelValidationError
from rest_framework import serializers


class HierarchySerializer(serializers.ModelSerializer):
    def save(self, **kwargs):
        try:
            return super().save(**kwargs)
        except ModelValidationError as exc:
            detail = exc.message_dict if hasattr(exc, "error_dict") else exc.messages
            raise serializers.ValidationError(detail) from exc


class OrganizationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Organization
        fields = ("public_id", "code", "name", "description", "timezone", "is_active")
        read_only_fields = ("public_id",)


class OrganizationUnitSerializer(HierarchySerializer):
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
        if self.instance and attrs.get("type", self.instance.type) != self.instance.type:
            raise serializers.ValidationError({"type": "Unit type changes require review."})
        if self.instance and "parent_unit_id" not in attrs:
            return attrs
        parent_id = attrs.pop("parent_unit_id", None)
        parent = None
        if parent_id:
            parent = OrganizationUnit.objects.filter(
                public_id=parent_id, organization=request.organization, is_active=True
            ).first()
            if parent is None:
                raise serializers.ValidationError({"parent_unit_id": "Invalid parent unit."})
        if self.instance and parent != self.instance.parent_unit:
            raise serializers.ValidationError({"parent_unit_id": "Reparenting requires review."})
        if not self.instance and not allows_target(request, unit=parent.pk if parent else None):
            raise serializers.ValidationError({"parent_unit_id": "Inaccessible parent unit."})
        attrs["parent_unit"] = parent
        return attrs


class SiteSerializer(HierarchySerializer):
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
        if "concern_id" not in attrs:
            return attrs
        concern_id = attrs.pop("concern_id")
        concern = OrganizationUnit.objects.filter(
            public_id=concern_id,
            organization=request.organization,
            type=OrganizationUnitType.CONCERN,
            is_active=True,
        ).first()
        if concern is None:
            raise serializers.ValidationError({"concern_id": "Invalid concern."})
        if self.instance and concern != self.instance.concern:
            raise serializers.ValidationError({"concern_id": "Reparenting requires review."})
        if self.instance is None and not allows_target(request, unit=concern.pk):
            raise serializers.ValidationError({"concern_id": "Inaccessible concern."})
        attrs["concern"] = concern
        return attrs


class LocationSerializer(HierarchySerializer):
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
        site_id = attrs.pop("site_id", None)
        site = self.instance.site if site_id is None and self.instance else None
        if site_id is not None:
            site = Site.objects.filter(
                public_id=site_id, organization=request.organization, is_active=True
            ).first()
        if site is None:
            raise serializers.ValidationError({"site_id": "Invalid site."})
        if self.instance and self.instance.site_id != site.pk:
            raise serializers.ValidationError({"site_id": "Location site cannot be changed."})
        parent = self.instance.parent_location if self.instance else None
        if "parent_location_id" in attrs:
            parent_id = attrs.pop("parent_location_id")
            parent = None
            if parent_id:
                parent = Location.objects.filter(
                    public_id=parent_id, site=site, is_active=True
                ).first()
                if parent is None:
                    raise serializers.ValidationError(
                        {"parent_location_id": "Invalid parent location."}
                    )
            if self.instance and parent != self.instance.parent_location:
                raise serializers.ValidationError(
                    {"parent_location_id": "Reparenting requires review."}
                )
        target = self.instance or parent
        if not allows_target(request, site=site.pk, location=target.pk if target else None):
            raise serializers.ValidationError({"site_id": "Inaccessible location scope."})
        attrs.update(site=site, parent_location=parent)
        return attrs
