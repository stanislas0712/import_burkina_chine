from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class SmsLog(models.Model):
    """Journal des SMS : statut, nombre d'essais, coût si l'opérateur le donne.

    Le numéro est conservé masqué ; le texte d'un SMS contenant un code n'est jamais gardé.
    """

    class Kind(models.TextChoices):
        OTP = "otp", _("Code de connexion")
        ORDER = "order", _("Suivi de commande")

    class Status(models.TextChoices):
        QUEUED = "queued", _("En file d'attente")
        SENT = "sent", _("Envoyé")
        FAILED = "failed", _("Échec")
        SKIPPED = "skipped", _("Non envoyé (désactivé par le client)")

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("destinataire"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    phone_masked = models.CharField(_("numéro (masqué)"), max_length=40)
    kind = models.CharField(_("type"), max_length=10, choices=Kind.choices)
    content = models.CharField(_("texte"), max_length=480, blank=True)
    order = models.ForeignKey(
        "orders.Order",
        verbose_name=_("commande"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    status = models.CharField(_("statut"), max_length=10, choices=Status.choices, default=Status.QUEUED)
    gateway = models.CharField(_("passerelle"), max_length=20, blank=True)
    provider_id = models.CharField(_("identifiant opérateur"), max_length=120, blank=True)
    attempts = models.PositiveSmallIntegerField(_("essais"), default=0)
    cost = models.CharField(_("coût"), max_length=40, blank=True)
    error = models.CharField(_("dernière erreur"), max_length=255, blank=True)
    created_at = models.DateTimeField(_("créé le"), auto_now_add=True, db_index=True)
    sent_at = models.DateTimeField(_("envoyé le"), null=True, blank=True)

    class Meta:
        verbose_name = _("SMS")
        verbose_name_plural = _("journal des SMS")
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.phone_masked} · {self.get_status_display()}"
