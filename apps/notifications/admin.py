from django.contrib import admin

from .models import SmsLog


@admin.register(SmsLog)
class SmsLogAdmin(admin.ModelAdmin):
    list_display = ["created_at", "kind", "phone_masked", "status", "attempts", "order", "gateway", "error"]
    list_filter = ["status", "kind", "gateway", "created_at"]
    search_fields = ["phone_masked", "order__number", "provider_id"]
    list_select_related = ["order"]
    readonly_fields = [f.name for f in SmsLog._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
