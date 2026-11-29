from rest_framework import serializers


class WidgetThreshold(serializers.Serializer):
    value = serializers.FloatField()
    level = serializers.ChoiceField(choices=("warning", "critical"))


class WidgetDisplay(serializers.Serializer):
    """Optional presentation hints; they never alter calculated values or completeness."""

    refresh_seconds = serializers.IntegerField(required=False, min_value=5, max_value=86400)
    time_range_hours = serializers.IntegerField(required=False, min_value=1, max_value=744)
    decimals = serializers.IntegerField(required=False, min_value=0, max_value=6)
    format = serializers.ChoiceField(
        required=False, choices=("number", "percent", "duration", "state")
    )
    thresholds = WidgetThreshold(many=True, required=False)
