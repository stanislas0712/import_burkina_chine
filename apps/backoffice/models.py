"""Paramètres du calcul de prix, réglés dans le back-office.

Chaque modèle est *versionné* : on ne modifie jamais une ligne, on en ajoute une
nouvelle. La ligne la plus récente est celle en vigueur. On garde ainsi
l'historique complet des taux et des marges (journal d'audit) et on peut savoir
avec quels paramètres un prix a été calculé.
"""

from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

RATE_VALIDATORS = [MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("5"))]


class FreightMode(models.TextChoices):
    AIR = "air", _("Aérien")
    SEA = "sea", _("Maritime")


class VersionedSetting(models.Model):
    created_at = models.DateTimeField(_("en vigueur depuis"), auto_now_add=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("saisi par"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    note = models.CharField(_("motif du changement"), max_length=255, blank=True)

    class Meta:
        abstract = True
        ordering = ["-created_at", "-pk"]
        get_latest_by = ["created_at", "pk"]

    @classmethod
    def current(cls, **filters):
        """La version en vigueur, ou None si rien n'a encore été saisi."""
        return cls.objects.filter(**filters).order_by("-created_at", "-pk").first()


class ExchangeRate(VersionedSetting):
    """T : combien de FCFA pour 1 yuan."""

    cny_to_xof = models.DecimalField(
        _("1 CNY en FCFA"),
        max_digits=10,
        decimal_places=4,
        validators=[MinValueValidator(Decimal("0.0001"))],
    )
    source = models.CharField(_("source"), max_length=100, blank=True, help_text=_("ex. BCEAO, API, manuel"))

    class Meta(VersionedSetting.Meta):
        verbose_name = _("taux de change")
        verbose_name_plural = _("taux de change")

    def __str__(self):
        return f"1 CNY = {self.cny_to_xof} FCFA ({self.created_at:%d/%m/%Y})"


class FreightRate(VersionedSetting):
    """F : tarif de fret Chine → Ouagadougou, par mode de transport."""

    mode = models.CharField(_("mode"), max_length=10, choices=FreightMode.choices)
    price_per_kg_xof = models.PositiveIntegerField(
        _("prix au kg (FCFA)"), default=0, help_text=_("Utilisé pour l'aérien.")
    )
    price_per_cbm_xof = models.PositiveIntegerField(
        _("prix au m³ (FCFA)"), default=0, help_text=_("Utilisé pour le maritime.")
    )
    volumetric_divisor = models.PositiveIntegerField(
        _("diviseur volumétrique"),
        default=6000,
        help_text=_("Aérien : poids volumétrique (kg) = L × l × h (cm) / diviseur."),
    )
    transit_days_min = models.PositiveSmallIntegerField(_("transit min (jours)"))
    transit_days_max = models.PositiveSmallIntegerField(_("transit max (jours)"))

    class Meta(VersionedSetting.Meta):
        verbose_name = _("tarif de fret")
        verbose_name_plural = _("tarifs de fret")

    def __str__(self):
        return f"{self.get_mode_display()} ({self.created_at:%d/%m/%Y})"


class PricingSettings(VersionedSetting):
    """Paramètres c, t, d, m de la formule et règles d'affichage du prix.

    P(FCFA) = [ P(CNY) × (1 + c) × T × (1 + t) + F ] × (1 + d) × (1 + m)
    """

    supplier_commission = models.DecimalField(
        _("c · commission fournisseuse"),
        max_digits=5,
        decimal_places=4,
        validators=RATE_VALIDATORS,
        help_text=_("En fraction : 0,05 = 5 %"),
    )
    transfer_fee = models.DecimalField(
        _("t · frais de transfert vers la Chine"), max_digits=5, decimal_places=4, validators=RATE_VALIDATORS
    )
    customs_rate = models.DecimalField(
        _("d · dédouanement et taxes"),
        max_digits=5,
        decimal_places=4,
        validators=RATE_VALIDATORS,
        help_text=_("Taux par défaut ; une catégorie peut avoir le sien."),
    )
    margin_rate = models.DecimalField(
        _("m · marge de l'agence"),
        max_digits=5,
        decimal_places=4,
        validators=RATE_VALIDATORS,
        help_text=_("Taux par défaut ; une catégorie peut avoir le sien. Inclure une marge de sécurité."),
    )
    default_freight_mode = models.CharField(
        _("mode de fret par défaut"), max_length=10, choices=FreightMode.choices, default=FreightMode.AIR
    )
    rounding_step_xof = models.PositiveIntegerField(
        _("arrondi du prix (FCFA)"),
        default=50,
        validators=[MinValueValidator(1)],
        help_text=_("Le prix est arrondi au multiple supérieur."),
    )
    price_alert_threshold = models.DecimalField(
        _("seuil d'alerte de variation"),
        max_digits=5,
        decimal_places=4,
        default=Decimal("0.05"),
        validators=RATE_VALIDATORS,
        help_text=_("Un produit recalculé dont le prix varie de plus de ce taux est signalé."),
    )
    processing_days = models.PositiveSmallIntegerField(
        _("délai d'achat en Chine (jours)"),
        default=5,
        help_text=_("Ajouté au transit pour le délai d'arrivée estimé."),
    )
    deposit_rate = models.DecimalField(
        _("acompte à la commande"),
        max_digits=5,
        decimal_places=4,
        default=Decimal("0.5"),
        validators=[MinValueValidator(Decimal("0.01")), MaxValueValidator(Decimal("1"))],
        help_text=_("Part du total payée à la commande ; doit couvrir au moins le prix d'achat en Chine."),
    )

    class Meta(VersionedSetting.Meta):
        verbose_name = _("paramètres de prix")
        verbose_name_plural = _("paramètres de prix")

    def __str__(self):
        return f"Paramètres du {self.created_at:%d/%m/%Y %H:%M}"


class ExchangeRateQuote(models.Model):
    """Taux du marché trouvé automatiquement sur Internet : une *proposition*.

    Il ne change aucun prix tant que l'agence ne l'a pas appliqué (il devient
    alors un ExchangeRate, le taux en vigueur).
    """

    fetched_at = models.DateTimeField(_("relevé le"), auto_now_add=True, db_index=True)
    cny_to_xof = models.DecimalField(_("1 CNY en FCFA"), max_digits=10, decimal_places=4)
    eur_to_cny = models.DecimalField(_("1 EUR en CNY"), max_digits=10, decimal_places=4)
    source = models.CharField(_("source"), max_length=100)
    market_date = models.DateField(_("date du cours"), null=True, blank=True)

    class Meta:
        verbose_name = _("taux du marché")
        verbose_name_plural = _("taux du marché")
        ordering = ["-fetched_at", "-pk"]

    def __str__(self):
        return f"1 CNY = {self.cny_to_xof} FCFA ({self.source})"

    @classmethod
    def latest(cls):
        return cls.objects.order_by("-fetched_at", "-pk").first()
