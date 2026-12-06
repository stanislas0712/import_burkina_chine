import json

from django.contrib import admin
from django.utils.html import format_html

from .models import Credit, Payment


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    """Consultation seule : un paiement ne change que par l'agrégateur ou par les services."""

    list_display = ["reference", "order", "kind", "amount_xof", "operator", "status", "created_at", "paid_at"]
    list_filter = ["status", "kind", "operator", "provider", "created_at"]
    search_fields = ["reference", "provider_reference", "order__number"]
    date_hierarchy = "created_at"
    list_select_related = ["order"]
    exclude = ["raw_response"]
    readonly_fields = [
        "reference",
        "order",
        "kind",
        "amount_xof",
        "operator",
        "provider",
        "provider_reference",
        "status",
        "failure_reason",
        "raw_display",
        "created_by",
        "created_at",
        "updated_at",
        "paid_at",
    ]

    @admin.display(description="réponse de l'agrégateur")
    def raw_display(self, obj):
        if not obj.raw_response:
            return "—"
        return format_html("<pre>{}</pre>", json.dumps(obj.raw_response, indent=2, ensure_ascii=False))

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Credit)
class CreditAdmin(admin.ModelAdmin):
    list_display = ["created_at", "client", "amount_xof", "step", "reason", "order", "created_by"]
    list_filter = ["step", "created_at"]
    search_fields = ["client__phone", "order__number", "reason"]
    list_select_related = ["client", "order", "created_by"]
    readonly_fields = [
        "client",
        "amount_xof",
        "step",
        "reason",
        "order",
        "payment",
        "created_by",
        "created_at",
    ]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
