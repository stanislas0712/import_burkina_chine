"""Paiements : seule porte d'entrée pour encaisser, valider et rembourser.

Règles :
- un paiement n'est validé qu'après vérification auprès de l'agrégateur, avec
  contrôle de la devise, du montant et de la référence ;
- chaque validation verrouille le paiement puis la commande (select_for_update) :
  une notification rejouée ou simultanée ne crédite jamais deux fois ;
- les statuts de commande passent par commandes.services.change_status.
"""

import logging
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.commandes import services as orders
from apps.commandes.models import Order
from apps.comptes.models import User
from apps.journal import services as journal

from . import providers
from .models import Credit, Payment

logger = logging.getLogger(__name__)

OS = Order.Status
K = Payment.Kind
PS = Payment.Status

# Statut de commande où chaque paiement est attendu, et statut atteint une fois payé.
EXPECTED_STATUS = {K.DEPOSIT: OS.PENDING_DEPOSIT, K.BALANCE: OS.ARRIVED}
PAID_STATUS = {K.DEPOSIT: OS.DEPOSIT_PAID, K.BALANCE: OS.BALANCE_PAID}
# Statuts où l'acompte est encaissé et la commande encore annulable (avant l'achat en Chine).
REFUNDABLE_STATUSES = (OS.DEPOSIT_PAID, OS.SENT_TO_SUPPLIER)


class PaymentError(Exception):
    pass


def round_up_5(amount: int) -> int:
    """Les agrégateurs n'acceptent que des montants multiples de 5 FCFA."""
    return -(-amount // 5) * 5


def kind_for(order: Order):
    for kind, status in EXPECTED_STATUS.items():
        if order.status == status:
            return kind
    return None


def credit_used(order: Order, kind) -> int:
    """Avoir net utilisé pour une étape (utilisations moins avoirs rétablis)."""
    return -sum(order.credits.filter(step=kind).values_list("amount_xof", flat=True))


def due_amount(order: Order, kind) -> int:
    """Reste à payer pour cette étape, une fois déduit l'avoir déjà utilisé pour elle."""
    base = order.deposit_xof if kind == K.DEPOSIT else order.balance_xof
    return max(0, base - credit_used(order, kind))


def is_allowed_redirect(url: str) -> bool:
    parts = urlsplit(url)
    if not parts.scheme and not parts.netloc:
        return url.startswith("/") and not url.startswith("//")
    return parts.scheme == "https" and parts.hostname in settings.PAYMENT_REDIRECT_HOSTS


def start_payment(order: Order, *, operator, by, urls_for):
    """Crée le paiement de l'étape en cours. Renvoie (paiement ou None, adresse où envoyer le client).

    `urls_for(payment)` donne les adresses absolues de notification et de retour.
    L'appel à l'agrégateur se fait hors transaction : un échec reste enregistré et
    aucun verrou n'est tenu pendant l'attente du réseau.
    """
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)
        kind = kind_for(order)
        if kind is None:
            raise PaymentError("Rien à payer pour cette commande pour l'instant.")
        if operator not in Payment.Operator.values:
            operator = Payment.Operator.OTHER

        # Avoir disponible : utilisé en priorité. Le compte est verrouillé pour qu'un avoir
        # ne serve jamais deux fois.
        User.objects.select_for_update().filter(pk=order.client_id).first()
        due = due_amount(order, kind)
        use = min(Credit.balance(order.client), due)
        if use > 0:
            label = "l'acompte" if kind == K.DEPOSIT else "le solde"
            Credit.objects.create(
                client=order.client,
                amount_xof=-use,
                step=kind,
                reason=f"Utilisé pour {label}",
                order=order,
                created_by=by,
            )
            due -= use
        if due == 0:
            orders.change_status(order, PAID_STATUS[kind], by=by, note="Payé avec l'avoir du client")
            journal.record(journal.Action.PAYMENT, actor=by, obj=order, changes={"avoir_utilise": use})
            return None, None

        provider = providers.get_provider()
        payment = Payment.objects.create(
            order=order,
            kind=kind,
            amount_xof=round_up_5(due),
            operator=operator,
            provider=provider.name,
            created_by=by,
        )

    try:
        url = provider.initiate(payment, urls_for(payment))
        if not is_allowed_redirect(url):
            logger.error(
                "Adresse de paiement refusée pour %s : %s", payment.reference, urlsplit(url).hostname
            )
            raise providers.ProviderError("Adresse de paiement non autorisée")
    except providers.ProviderError as exc:
        logger.warning("Initialisation du paiement %s impossible : %s", payment.reference, exc)
        with transaction.atomic():
            payment.status = PS.FAILED
            payment.failure_reason = str(exc)[:255]
            payment.save()
            _release_credit(payment)
        raise PaymentError("Le service de paiement ne répond pas. Réessayez dans un instant.") from exc

    payment.status = PS.PENDING
    payment.save()
    journal.record(
        journal.Action.PAYMENT,
        actor=by,
        obj=payment,
        changes={"status": [None, PS.PENDING], "montant": payment.amount_xof, "avoir_utilise": use},
    )
    return payment, url


def _release_credit(payment: Payment):
    """Rend l'avoir réservé pour l'étape si plus aucun paiement de cette étape n'est en cours."""
    order = payment.order
    running = order.payments.filter(kind=payment.kind, status__in=(PS.INITIATED, PS.PENDING)).exclude(
        pk=payment.pk
    )
    if running.exists() or order.status != EXPECTED_STATUS.get(payment.kind):
        return
    used = credit_used(order, payment.kind)
    if used > 0:
        Credit.objects.create(
            client=order.client,
            amount_xof=used,
            step=payment.kind,
            reason="Avoir rétabli (paiement non abouti)",
            order=order,
            payment=payment,
        )


def confirm_payment(reference: str, *, source: str) -> Payment:
    """Vérifie un paiement auprès de l'agrégateur et en tire les conséquences.

    Appelée par la notification de l'agrégateur, la réconciliation et la page simulée.
    Sans effet sur un paiement déjà terminé (idempotence).
    """
    with transaction.atomic():
        payment = Payment.objects.select_for_update().select_related("order").get(reference=reference)
        if payment.is_final or payment.kind == K.REFUND:
            return payment
        result = providers.get_provider(payment.provider).check(payment)
        payment.raw_response = {**payment.raw_response, "check": result.raw}
        before = payment.status

        if result.status == providers.PENDING:
            payment.status = PS.PENDING
            payment.save()
            return payment

        if result.status == providers.REFUSED:
            payment.status = PS.FAILED
            payment.failure_reason = (result.message or "Paiement refusé")[:255]
            payment.save()
            _release_credit(payment)
            journal.record(
                journal.Action.PAYMENT, obj=payment, changes={"status": [before, PS.FAILED]}, note=source
            )
            return payment

        if result.currency != "XOF" or result.amount_xof != payment.amount_xof:
            payment.status = PS.FAILED
            payment.failure_reason = (
                f"Anomalie à vérifier : reçu {result.amount_xof} {result.currency}, "
                f"attendu {payment.amount_xof} XOF"
            )[:255]
            payment.save()
            logger.error("Paiement %s : montant ou devise incorrects.", payment.reference)
            journal.record(
                journal.Action.PAYMENT,
                obj=payment,
                changes={"status": [before, PS.FAILED], "montant_recu": result.amount_xof},
                note=f"Anomalie montant/devise ({source})",
            )
            return payment

        payment.status = PS.SUCCEEDED
        payment.paid_at = timezone.now()
        payment.operator = result.operator or payment.operator
        payment.provider_reference = result.provider_reference or payment.provider_reference
        payment.save()

        order = Order.objects.select_for_update().get(pk=payment.order_id)
        if order.status == EXPECTED_STATUS[payment.kind]:
            orders.change_status(order, PAID_STATUS[payment.kind], note=f"Paiement {payment.reference}")
            note = source
        else:
            # Payé alors que l'étape était déjà réglée (double paiement, commande annulée…) :
            # l'argent n'est jamais perdu, il devient un avoir du client.
            Credit.objects.create(
                client=order.client,
                amount_xof=payment.amount_xof,
                reason=f"Paiement {payment.reference} reçu en double : converti en avoir",
                order=order,
                payment=payment,
            )
            note = f"{source} · converti en avoir"
        journal.record(
            journal.Action.PAYMENT,
            obj=payment,
            changes={"status": [before, PS.SUCCEEDED], "montant": payment.amount_xof},
            note=note,
        )
        return payment


def reconcile(now=None) -> dict:
    """Interroge l'agrégateur pour les paiements restés en attente ; expire les plus vieux."""
    now = now or timezone.now()
    expiry = now - timedelta(minutes=settings.PAYMENT_EXPIRY_MINUTES)
    stats = {"checked": 0, "expired": 0, "errors": 0}
    waiting = Payment.objects.filter(
        status__in=(PS.INITIATED, PS.PENDING), created_at__lt=now - timedelta(minutes=2)
    ).exclude(kind=K.REFUND)
    for reference, created_at in waiting.values_list("reference", "created_at"):
        try:
            payment = confirm_payment(reference, source="réconciliation")
            stats["checked"] += 1
        except Exception as exc:  # un paiement en erreur ne bloque pas les autres
            logger.warning("Réconciliation du paiement %s impossible : %s", reference, exc.__class__.__name__)
            stats["errors"] += 1
            continue
        if not payment.is_final and created_at < expiry:
            with transaction.atomic():
                payment = Payment.objects.select_for_update().get(pk=payment.pk)
                if not payment.is_final:
                    payment.status = PS.EXPIRED
                    payment.failure_reason = "Délai de paiement dépassé"
                    payment.save()
                    _release_credit(payment)
                    stats["expired"] += 1
    return stats


@transaction.atomic
def cancel_and_refund(order: Order, *, by, mode: str, reason: str, proof: str = "") -> int:
    """Annule une commande avant l'achat en Chine et rend ce que le client a payé.

    mode « credit » : avoir utilisable sur une prochaine commande.
    mode « manual » : remboursement fait hors plateforme (Mobile Money), tracé avec sa preuve.
    Renvoie le montant rendu.
    """
    reason = (reason or "").strip()
    if not reason:
        raise PaymentError("Indiquez le motif du remboursement.")
    if mode not in ("credit", "manual"):
        raise PaymentError("Mode de remboursement inconnu.")
    if mode == "manual" and not proof.strip():
        raise PaymentError("Indiquez la référence du remboursement Mobile Money (preuve).")
    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.status not in REFUNDABLE_STATUSES:
        raise PaymentError("Remboursement possible seulement avant l'achat en Chine.")
    paid = list(order.payments.select_for_update().filter(status=PS.SUCCEEDED).exclude(kind=K.REFUND))
    amount = sum(p.amount_xof for p in paid) + credit_used(order, K.DEPOSIT) + credit_used(order, K.BALANCE)

    orders.change_status(order, OS.CANCELLED, by=by, note=f"Annulée et remboursée : {reason}"[:255])
    if mode == "credit":
        Credit.objects.create(
            client=order.client,
            amount_xof=amount,
            reason=f"Remboursement : {reason}"[:255],
            order=order,
            created_by=by,
        )
    else:
        Payment.objects.create(
            order=order,
            kind=K.REFUND,
            amount_xof=amount,
            provider="manual",
            provider_reference=proof.strip()[:100],
            status=PS.SUCCEEDED,
            paid_at=timezone.now(),
            failure_reason=reason[:255],
            created_by=by,
        )
    for payment in paid:
        payment.status = PS.REFUNDED
        payment.save(update_fields=["status", "updated_at"])
    journal.record(
        journal.Action.REFUND,
        actor=by,
        obj=order,
        changes={"montant": amount, "mode": mode, "preuve": proof.strip()[:100]},
        note=reason,
    )
    return amount
