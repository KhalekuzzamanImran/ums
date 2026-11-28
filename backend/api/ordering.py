from rest_framework.filters import OrderingFilter


class StableOrderingFilter(OrderingFilter):
    def get_ordering(self, request, queryset, view):
        ordering = list(super().get_ordering(request, queryset, view) or queryset.query.order_by)
        if not any(field.lstrip("-") == "pk" for field in ordering):
            ordering.append("pk")
        return ordering
