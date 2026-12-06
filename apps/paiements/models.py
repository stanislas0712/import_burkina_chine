import secrets

from django.conf import settings
from django.db import models
from django.db.models import Sum
from django.utils.translation import gettext_lazy as _


class Payment(models.Model):
    """Un paiement Mobile Money (acompte ou solde) ou un remboursement.

    Le statut ne passe à « réussi » qu'après vérification auprès de l'agrégateur
    (notification ou réconciliation), jamais sur le simple retour du navigateur.
    """

    class Kind(models.TextChoices):
        DEPOSIT = "deposit", _("Acompte")
        BALANCE = "balance", _("Solde")
        REFUND = "refund", _("Remboursement")

    class Operator(models.TextChoices):
        ORANGE = "orange", _("Orange Money")
        MOOV = "moov", _("Moov Money")
        OTHER = "other", _("Autre / non précisé")

    class Status(models.TextChoices):
        INITIATED = "initiated", _("Initié")
        PENDING = "pending", _("En attente")
        SUCCEEDED = "succeeded", _("Réussi")
        FAILED = "failed", _("Échoué")
        EXPIRED = "expired", _("Expiré")
        REFUNDED = "refunded", _("Remboursé")

    FINAL = (Status.SUCCEEDED, Status.FAILED, Status.EXPIRED, Status.REFUNDED)

    order = models.ForeignKey(
        "orders.Order", verbose_name=_("commande"), on_delete=models.PROTECT, related_name="payments"
    )
    kind = models.CharField(_("type"), max_length=10, choices=Kind.choices)
    amount_xof = models.PositiveIntegerField(_("montant (FCFA)"))
    operator = models.CharField(
        _("opérateur"), max_length=10, choices=Operator.choices, default=Operator.OTHER
    )
    provider = models.CharField(_("agrégateur"), max_length=20)
    reference = models.CharField(_("référence interne"), max_length=40, unique=True, editable=False)
    provider_reference = models.CharField(_("référence agrégateur"), max_length=100, blank=True)
    status = models.CharField(
        _("statut"), max_length=10, choices=Status.choices, default=Status.INITIATED, db_index=True
    )
    failure_reason = models.CharField(_("motif d'échec"), max_length=255, blank=True)
    # Réponse de l'agrégateur, sans clé ni donnée sensible (voir providers.sanitize).
    raw_response = models.JSONField(_("réponse de l'agrégateur"), default=dict, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("initié par"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(_("créé le"), auto_now_add=True)
    updated_at = models.DateTimeField(_("modifié le"), auto_now=True)
    paid_at = models.DateTimeField(_("payé le"), null=True, blank=True)

    class Meta:
        verbose_name = _("paiement")
        verbose_name_plural = _("paiements")
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.reference} · {self.get_kind_display()} · {self.amount_xof} FCFA"

    def save(self, *args, **kwargs):
        if not self.reference:
            # Lettres et chiffres seulement : accepté tel quel par les agrégateurs.
            self.reference = "PAY" + secrets.token_hex(8).upper()
        super().save(*args, **kwargs)

    @property
    def is_final(self):
        return self.status in self.FINAL


class Credit(models.Model):
    """Avoir du client : registre de mouvements (positif = accordé, négatif = utilisé)."""

    client = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_("client"), on_delete=models.PROTECT, related_name="credits"
    )
    amount_xof = models.IntegerField(_("montant (FCFA)"))
    # Étape payée avec l'avoir (acompte / solde) : sert à calculer le reste à payer
    # et à rendre l'avoir si le paiement échoue. Vide pour un avoir accordé.
    step = models.CharField(_("étape"), max_length=10, choices=Payment.Kind.choices, blank=True)
    reason = models.CharField(_("motif"), max_length=255)
    order = models.ForeignKey(
        "orders.Order",
        verbose_name=_("commande"),
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="credits",
    )
    payment = models.ForeignKey(
        Payment, verbose_name=_("paiement"), on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("par"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(_("date"), auto_now_add=True)

    class Meta:
        verbose_name = _("avoir")
        verbose_name_plural = _("avoirs")
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.client} · {self.amount_xof:+d} FCFA · {self.reason}"

    @classmethod
    def balance(cls, client) -> int:
        return cls.objects.filter(client=client).aggregate(total=Sum("amount_xof"))["total"] or 0
