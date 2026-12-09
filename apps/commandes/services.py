from decimal import ROUND_CEILING, Decimal

from django.conf import settings
from django.db import transaction

from apps.backoffice.models import PricingSettings
from apps.catalogue.pricing import goods_cost_xof
from apps.journal import services as journal
from apps.notifications import services as notifications

from .models import Order, OrderItem, OrderStatusLog

S = Order.Status

ALLOWED_TRANSITIONS = {
    S.PENDING_DEPOSIT: {S.DEPOSIT_PAID, S.CANCELLED},
    S.DEPOSIT_PAID: {S.SENT_TO_SUPPLIER, S.CANCELLED},
    S.SENT_TO_SUPPLIER: {S.PURCHASED, S.CANCELLED},  # rupture signalée par la fournisseuse
    S.PURCHASED: {S.SHIPPED},
    S.SHIPPED: {S.ARRIVED},
    S.ARRIVED: {S.BALANCE_PAID},
    S.BALANCE_PAID: {S.DELIVERED},
    S.DELIVERED: set(),
    S.CANCELLED: set(),
}

# Étapes montrées au client dans le suivi (sans « Annulée »).
TIMELINE = [s for s in S if s != S.CANCELLED]

DEFAULT_DEPOSIT_RATE = Decimal("0.5")


class OrderError(Exception):
    pass


def deposit_rate() -> Decimal:
    current = PricingSettings.current()
    return current.deposit_rate if current else DEFAULT_DEPOSIT_RATE


def compute_deposit(lines, total_xof: int) -> int:
    """Acompte = pourcentage du total, sans jamais être inférieur au coût d'achat estimé en Chine."""
    deposit = int((Decimal(total_xof) * deposit_rate()).to_integral_value(rounding=ROUND_CEILING))
    goods_cost = 0
    for line in lines:
        goods = goods_cost_xof(line.product, line.variant)
        goods_cost += int(goods.to_integral_value(rounding=ROUND_CEILING)) * line.quantity
    return min(total_xof, max(deposit, goods_cost))


def delivery_fee(method) -> int:
    return settings.DELIVERY_FEE_XOF if method == Order.Delivery.HOME else 0


@transaction.atomic
def create_order(*, client, lines, delivery_method, contact_name, contact_phone, address="", note=""):
    if not lines:
        raise OrderError("Votre panier est vide.")
    for line in lines:
        if line.below_minimum:
            raise OrderError(
                f"« {line.product.name} » : minimum {line.product.min_order_qty} pièces par commande."
            )
    if delivery_method == Order.Delivery.HOME and not address.strip():
        raise OrderError("Indiquez l'adresse de livraison.")

    subtotal = sum(line.line_total_xof for line in lines)
    fee = delivery_fee(delivery_method)
    total = subtotal + fee
    order = Order.objects.create(
        client=client,
        delivery_method=delivery_method,
        contact_name=contact_name,
        contact_phone=contact_phone,
        address=address,
        note=note,
        subtotal_xof=subtotal,
        delivery_fee_xof=fee,
        total_xof=total,
        deposit_xof=compute_deposit(lines, total),
        estimated_days_max=max((line.product.estimated_days_max or 0) for line in lines) or None,
    )
    OrderItem.objects.bulk_create(
        OrderItem(
            order=order,
            product=line.product,
            variant=line.variant,
            product_name=line.product.name,
            variant_label=str(line.variant) if line.variant else "",
            unit_price_xof=line.unit_price_xof,
            quantity=line.quantity,
        )
        for line in lines
    )
    OrderStatusLog.objects.create(order=order, to_status=order.status, changed_by=client)
    return order


@transaction.atomic
@transaction.atomic
def change_status(order: Order, to_status, *, by=None, note=""):
    # Verrou sur la ligne : deux changements simultanés ne peuvent pas partir du même statut.
    order.status = Order.objects.select_for_update().values_list("status", flat=True).get(pk=order.pk)
    if to_status not in ALLOWED_TRANSITIONS[S(order.status)]:
        raise OrderError(
            f"Passage impossible de « {order.get_status_display()} » à « {S(to_status).label} »."
        )
    from_status = order.status
    order.status = to_status
    order.save(update_fields=["status", "updated_at"])
    OrderStatusLog.objects.create(
        order=order, from_status=from_status, to_status=to_status, changed_by=by, note=note
    )
    notifications.order_status_changed(order, to_status)
    journal.record(
        journal.Action.ORDER_STATUS,
        actor=by,
        obj=order,
        changes={"status": [from_status, to_status]},
        note=note,
    )
    return order
