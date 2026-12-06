from django import forms
from django.contrib import admin, messages
from django.template.response import TemplateResponse
from django.utils.translation import gettext_lazy as _

from apps.paiements import services as refunds

from . import services
from .models import Order, OrderItem, OrderStatusLog

S = Order.Status


class RefundForm(forms.Form):
    mode = forms.ChoiceField(
        label=_("Mode"),
        choices=[
            ("credit", _("Avoir sur une prochaine commande")),
            ("manual", _("Remboursement Mobile Money fait hors plateforme")),
        ],
        widget=forms.RadioSelect,
        initial="credit",
    )
    reason = forms.CharField(label=_("Motif"), max_length=200)
    proof = forms.CharField(
        label=_("Référence du remboursement Mobile Money"),
        max_length=100,
        required=False,
        help_text=_("Obligatoire pour un remboursement hors plateforme."),
    )


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    fields = ["product", "variant", "product_name", "variant_label", "unit_price_xof", "quantity"]
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class OrderStatusLogInline(admin.TabularInline):
    model = OrderStatusLog
    extra = 0
    fields = ["created_at", "from_status", "to_status", "changed_by", "note"]
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


def _transition_action(target):
    def action(modeladmin, request, queryset):
        done, errors = 0, []
        for order in queryset:
            if target == S.CANCELLED and order.payments.filter(status="succeeded").exists():
                errors.append(f"{order.number} : déjà payée, utilisez « Annuler et rembourser ».")
                continue
            try:
                services.change_status(order, target, by=request.user)
                done += 1
            except services.OrderError as exc:
                errors.append(f"{order.number} : {exc}")
        if done:
            modeladmin.message_user(request, f"{done} commande(s) passée(s) à « {target.label} ».")
        for error in errors:
            modeladmin.message_user(request, error, messages.WARNING)

    action.__name__ = f"to_{target.value}"
    action.short_description = _("Passer à « %(label)s »") % {"label": target.label}
    return action


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ["number", "client", "status", "total_xof", "deposit_xof", "delivery_method", "created_at"]
    list_filter = ["status", "delivery_method", "created_at"]
    search_fields = ["number", "client__phone", "contact_name", "contact_phone"]
    date_hierarchy = "created_at"
    inlines = [OrderItemInline, OrderStatusLogInline]
    readonly_fields = [
        "number",
        "client",
        "status",
        "subtotal_xof",
        "delivery_fee_xof",
        "total_xof",
        "deposit_xof",
        "estimated_days_max",
        "created_at",
        "updated_at",
    ]
    # « Acompte payé » et « Solde payé » ne s'obtiennent que par un paiement vérifié.
    actions = [
        *(_transition_action(s) for s in S if s not in (S.PENDING_DEPOSIT, S.DEPOSIT_PAID, S.BALANCE_PAID)),
        "cancel_and_refund",
    ]

    @admin.action(description=_("Annuler et rembourser (avoir ou Mobile Money)"))
    def cancel_and_refund(self, request, queryset):
        form = RefundForm(request.POST if "apply" in request.POST else None)
        if form.is_bound and form.is_valid():
            for order in queryset:
                try:
                    amount = refunds.cancel_and_refund(
                        order,
                        by=request.user,
                        mode=form.cleaned_data["mode"],
                        reason=form.cleaned_data["reason"],
                        proof=form.cleaned_data["proof"],
                    )
                except refunds.PaymentError as exc:
                    self.message_user(request, f"{order.number} : {exc}", messages.ERROR)
                else:
                    self.message_user(
                        request, f"{order.number} : annulée, {amount} FCFA rendus.", messages.SUCCESS
                    )
            return None
        return TemplateResponse(
            request,
            "admin/orders/order/rembourser.html",
            {
                **self.admin_site.each_context(request),
                "title": _("Annuler et rembourser"),
                "opts": self.model._meta,
                "orders": queryset,
                "form": form,
                "action_checkbox_name": admin.helpers.ACTION_CHECKBOX_NAME,
            },
        )

    def has_add_permission(self, request):
        return False
