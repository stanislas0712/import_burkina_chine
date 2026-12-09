"""Envoi des SMS : file d'attente Celery, journal, textes du suivi de commande."""

from django.conf import settings
from django.db import transaction
from django.urls import reverse

from apps.comptes.confidentialite import mask_phone

from .models import SmsLog

# SMS envoyé au client à chaque étape clé de sa commande (pas pour « transmise à la fournisseuse »).
ORDER_MESSAGES = {
    "deposit_paid": "acompte de {deposit} FCFA reçu pour la commande {number}. "
    "Nous lançons l'achat en Chine.",
    "purchased": "commande {number} achetée en Chine. Nous vous prévenons dès l'expédition.",
    "shipped": "commande {number} expédiée vers le Burkina.",
    "arrived": "commande {number} arrivée à Ouagadougou. Payez le solde de {balance} FCFA : {url}",
    "delivered": "commande {number} remise. Merci pour votre confiance !",
    "cancelled": "commande {number} annulée. Le montant déjà payé vous est rendu. Détails : {url}",
}
BALANCE_PAID = {
    "pickup": "solde reçu, commande {number} prête au retrait à l'agence de Ouagadougou.",
    "home": "solde reçu, commande {number} en cours de livraison.",
}


def queue_sms(phone: str, message: str, *, kind, user=None, order=None, sensitive=False) -> SmsLog:
    """Enregistre le SMS puis le confie à Celery une fois la transaction validée.

    `sensitive` : le texte contient un code, il n'est pas conservé dans le journal.
    """
    from .tasks import deliver_sms

    log = SmsLog.objects.create(
        user=user,
        phone_masked=mask_phone(phone),
        kind=kind,
        content="[contenu masqué : code]" if sensitive else message[:480],
        order=order,
        gateway=settings.SMS_GATEWAY,
    )
    transaction.on_commit(lambda: deliver_sms.delay(log.pk, phone, message))
    return log


def _fcfa(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def order_message(order, status) -> str | None:
    template = (
        BALANCE_PAID.get(order.delivery_method) if status == "balance_paid" else ORDER_MESSAGES.get(status)
    )
    if template is None:
        return None
    url = (
        settings.SITE_URL.rstrip("/") + reverse("orders:detail", args=[order.number])
        if settings.SITE_URL
        else ""
    )
    text = template.format(
        number=order.number,
        deposit=_fcfa(order.deposit_xof),
        balance=_fcfa(order.balance_xof),
        url=url or "votre espace client",
    )
    return f"{settings.SITE_NAME} : {text}"


def order_status_changed(order, status):
    """SMS de suivi au titulaire du compte (numéro vérifié par code), s'il ne les a pas désactivés."""
    message = order_message(order, status)
    if message is None:
        return None
    client = order.client
    if not client.sms_notifications:
        return SmsLog.objects.create(
            user=client,
            phone_masked=mask_phone(client.phone),
            kind=SmsLog.Kind.ORDER,
            content=message,
            order=order,
            status=SmsLog.Status.SKIPPED,
        )
    return queue_sms(client.phone, message, kind=SmsLog.Kind.ORDER, user=client, order=order)
