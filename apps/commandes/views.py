from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.catalogue.models import Product, ProductVariant
from apps.comptes.telephone import PhoneError, normalize_phone
from apps.paiements.models import Credit

from . import services
from .cart import Cart
from .models import Order


def _qty(value, default=1):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def cart_view(request):
    cart = Cart(request)
    lines = cart.lines()
    subtotal = cart.subtotal(lines)
    return render(
        request,
        "commandes/cart.html",
        {"lines": lines, "subtotal": subtotal, "deposit_rate": services.deposit_rate()},
    )


@require_POST
def cart_add(request):
    product = get_object_or_404(Product, pk=request.POST.get("product"), status=Product.Status.PUBLISHED)
    variant = None
    if request.POST.get("variant"):
        variant = get_object_or_404(
            ProductVariant, pk=request.POST["variant"], product=product, is_active=True
        )
    quantity = max(_qty(request.POST.get("quantity"), product.min_order_qty), 1)
    cart = Cart(request)
    cart.add(product, quantity, variant)
    if request.POST.get("buy_now"):
        return redirect("orders:checkout")
    if request.htmx:
        response = render(request, "commandes/_cart_badge.html", {"cart_count": cart.count, "oob": True})
        response["HX-Trigger"] = "cart-added"
        return response
    messages.success(request, f"« {product.name} » ajouté au panier.")
    return redirect("orders:cart")


@require_POST
def cart_update(request, key):
    cart = Cart(request)
    if "remove" in request.POST:
        cart.remove(key)
    else:
        cart.set(key, _qty(request.POST.get("quantity")))
    return redirect("orders:cart")


@login_required
def checkout(request):
    cart = Cart(request)
    lines = cart.lines()
    if not lines:
        messages.info(request, "Votre panier est vide.")
        return redirect("orders:cart")
    user = request.user
    data = {
        "delivery_method": request.POST.get("delivery_method", Order.Delivery.PICKUP),
        "contact_name": request.POST.get("contact_name", user.get_full_name()).strip()[:150],
        "contact_phone": request.POST.get("contact_phone", user.phone).strip()[:20],
        "address": request.POST.get("address", "").strip()[:255],
        "note": request.POST.get("note", "").strip()[:255],
    }
    if data["delivery_method"] not in Order.Delivery.values:
        data["delivery_method"] = Order.Delivery.PICKUP
    error = None
    if request.method == "POST":
        if not data["contact_name"] or not data["contact_phone"]:
            error = "Indiquez le nom et le téléphone du destinataire."
        else:
            try:
                data["contact_phone"] = normalize_phone(data["contact_phone"])
            except PhoneError as exc:
                error = f"Téléphone du destinataire : {exc}"
        if not error:
            try:
                order = services.create_order(client=user, lines=lines, **data)
            except services.OrderError as exc:
                error = str(exc)
            else:
                cart.clear()
                messages.success(
                    request, f"Commande {order.number} enregistrée. Payez l'acompte pour la valider."
                )
                return redirect("orders:detail", number=order.number)
    subtotal = cart.subtotal(lines)
    fee = services.delivery_fee(data["delivery_method"])
    # Montants pour chaque mode de remise : le récapitulatif suit le choix sans recharger la page.
    options = {}
    for method in Order.Delivery.values:
        total = subtotal + services.delivery_fee(method)
        deposit = services.compute_deposit(lines, total)
        options[method] = {
            "fee": services.delivery_fee(method),
            "total": total,
            "deposit": deposit,
            "balance": total - deposit,
        }
    return render(
        request,
        "commandes/checkout.html",
        {
            "lines": lines,
            "data": data,
            "error": error,
            "subtotal": subtotal,
            "delivery_fee": fee,
            "home_fee": settings.DELIVERY_FEE_XOF,
            "amounts": options[data["delivery_method"]],
            "amounts_by_method": options,
            "delivery_choices": Order.Delivery.choices,
        },
    )


@login_required
def order_list(request):
    orders = request.user.orders.prefetch_related("items__product__images")
    status = request.GET.get("statut")
    if status in Order.Status.values:
        orders = orders.filter(status=status)
    return render(
        request,
        "commandes/order_list.html",
        {"orders": orders, "status": status, "statuses": Order.Status.choices},
    )


@login_required
def order_detail(request, number):
    order = get_object_or_404(
        Order.objects.prefetch_related("items__product__images", "status_logs"),
        number=number,
        client=request.user,
    )
    reached = {log.to_status for log in order.status_logs.all()} | {order.status}
    dates = {log.to_status: log.created_at for log in order.status_logs.all()}
    timeline = [
        {
            "status": s,
            "label": s.label,
            "done": s in reached,
            "current": s == order.status,
            "date": dates.get(s),
        }
        for s in services.TIMELINE
    ]
    return render(
        request,
        "commandes/order_detail.html",
        {
            "order": order,
            "timeline": timeline,
            "payments": order.payments.exclude(status="initiated"),
            "pending_payment": order.payments.filter(status="pending").first(),
            "credit": Credit.balance(request.user),
            "operators": [("orange", "Orange Money"), ("moov", "Moov Money")],
        },
    )
