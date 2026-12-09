from urllib.parse import urlencode

from django.contrib import admin, messages
from django.forms.models import model_to_dict
from django.shortcuts import get_object_or_404, redirect
from django.urls import path, reverse
from django.views.decorators.http import require_POST

from apps.catalogue.templatetags.store import num

from .exchange import ExchangeRateUnavailable, apply_quote, fetch_market_rate, gap_percent
from .models import ExchangeRate, ExchangeRateQuote, FreightRate, PricingSettings


class VersionedSettingAdmin(admin.ModelAdmin):
    """Ajout seulement : une modification = une nouvelle version, l'historique reste intact."""

    readonly_fields = ["created_at", "created_by"]

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_changeform_initial_data(self, request):
        """Pré-remplit le formulaire avec la version en vigueur."""
        initial = super().get_changeform_initial_data(request)
        filters = {"mode": request.GET["mode"]} if "mode" in request.GET else {}
        current = self.model.current(**filters)
        if current is not None:
            exclude = {"id", "created_at", "created_by", "note"}
            initial = {**{k: v for k, v in model_to_dict(current).items() if k not in exclude}, **initial}
        return initial

    def save_model(self, request, obj, form, change):
        obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(ExchangeRate)
class ExchangeRateAdmin(VersionedSettingAdmin):
    """Taux en vigueur + proposition du taux du marché relevé sur Internet."""

    list_display = ["created_at", "cny_to_xof", "source", "created_by", "note"]
    change_list_template = "admin/backoffice/exchangerate/change_list.html"

    def get_urls(self):
        wrap = self.admin_site.admin_view
        return [
            path("marche/actualiser/", wrap(require_POST(self.refresh_view)), name="backoffice_rate_refresh"),
            path(
                "marche/<int:pk>/appliquer/",
                wrap(require_POST(self.apply_view)),
                name="backoffice_rate_apply",
            ),
        ] + super().get_urls()

    def changelist_view(self, request, extra_context=None):
        quote = ExchangeRateQuote.latest()
        current = ExchangeRate.current()
        context = {
            "quote": quote,
            "current": current,
            "gap": gap_percent(quote, current),
            "can_add": self.has_add_permission(request),
        }
        if quote is not None:
            day = quote.market_date or quote.fetched_at.date()
            context["edit_url"] = (
                reverse("admin:backoffice_exchangerate_add")
                + "?"
                + urlencode(
                    {
                        "cny_to_xof": quote.cny_to_xof,
                        "source": quote.source,
                        "note": f"Taux du marché du {day:%d/%m/%Y}",
                    }
                )
            )
        return super().changelist_view(request, {**context, **(extra_context or {})})

    def refresh_view(self, request):
        if not self.has_add_permission(request):
            return redirect("admin:backoffice_exchangerate_changelist")
        try:
            quote = fetch_market_rate()
        except ExchangeRateUnavailable as exc:
            self.message_user(request, str(exc), messages.ERROR)
        else:
            self.message_user(request, f"Taux du marché relevé : 1 CNY = {num(quote.cny_to_xof)} FCFA.")
        return redirect("admin:backoffice_exchangerate_changelist")

    def apply_view(self, request, pk):
        if not self.has_add_permission(request):
            return redirect("admin:backoffice_exchangerate_changelist")
        quote = get_object_or_404(ExchangeRateQuote, pk=pk)
        apply_quote(quote, request.user)
        self.message_user(
            request,
            f"Nouveau taux en vigueur : 1 CNY = {num(quote.cny_to_xof)} FCFA. "
            "Les prix du catalogue sont recalculés.",
            messages.SUCCESS,
        )
        return redirect("admin:backoffice_exchangerate_changelist")


@admin.register(ExchangeRateQuote)
class ExchangeRateQuoteAdmin(admin.ModelAdmin):
    """Historique des taux du marché relevés (lecture seule)."""

    list_display = ["fetched_at", "cny_to_xof", "eur_to_cny", "market_date", "source"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(FreightRate)
class FreightRateAdmin(VersionedSettingAdmin):
    list_display = [
        "created_at",
        "mode",
        "price_per_kg_xof",
        "price_per_cbm_xof",
        "transit_days_min",
        "transit_days_max",
        "created_by",
    ]
    list_filter = ["mode"]


@admin.register(PricingSettings)
class PricingSettingsAdmin(VersionedSettingAdmin):
    list_display = [
        "created_at",
        "supplier_commission",
        "transfer_fee",
        "customs_rate",
        "margin_rate",
        "default_freight_mode",
        "created_by",
    ]
