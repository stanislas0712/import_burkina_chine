import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ImproperlyConfigured
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.commandes.models import Order

from . import providers, services
from .models import Payment

logger = logging.getLogger(__name__)


def _absolute(request, path):
    base = settings.SITE_URL.rstrip("/")
    return f"{base}{path}" if base else request.build_absolute_uri(path)


@login_required
@require_POST
def start(request, number):
    order = get_object_or_404(Order, number=number, client=request.user)

    def urls_for(payment):
        return {
            "notify": _absolute(request, reverse("payments:notify", args=[payment.provider])),
            "return": _absolute(request, reverse("payments:status", args=[payment.reference])),
        }

    try:
        payment, url = services.start_payment(
            order, operator=request.POST.get("operator", ""), by=request.user, urls_for=urls_for
        )
    except services.PaymentError as exc:
        messages.error(request, str(exc))
        return redirect("orders:detail", number=number)
    if payment is None:
        messages.success(request, "Payé avec votre avoir. Merci !")
        return redirect("orders:detail", number=number)
    return redirect(url)


@csrf_exempt  # l'agrégateur peut revenir ici en POST ; la page ne fait que lire
def status(request, reference):
    """Page de retour « paiement en cours ». N'écrit rien : le statut vient de la notification."""
    if request.method == "POST":
        # Retour en POST depuis le site de l'agrégateur : le cookie de session (SameSite=Lax)
        # n'est pas envoyé. On repasse en GET, qui, lui, le porte.
        return redirect(request.path, permanent=False)
    if not request.user.is_authenticated:
        return redirect(f"{reverse('accounts:login')}?next={request.path}")
    payment = get_object_or_404(
        Payment.objects.select_related("order"), reference=reference, order__client=request.user
    )
    template = "paiements/_statut.html" if request.htmx else "paiements/statut.html"
    return render(request, template, {"payment": payment, "order": payment.order})


@csrf_exempt  # appel de serveur à serveur ; authentifié par le jeton de l'agrégateur
def notify(request, provider):
    if request.method == "GET":
        return HttpResponse("OK")  # test de disponibilité de l'adresse
    if request.method != "POST":
        return HttpResponse(status=405)
    try:
        gateway = providers.get_provider(provider)
    except ImproperlyConfigured:
        raise Http404 from None
    try:
        reference = gateway.notification_reference(request)
    except providers.NotificationRejected as exc:
        logger.warning("Notification de paiement refusée (%s) : %s", provider, exc)
        return HttpResponse(status=403)
    if not Payment.objects.filter(reference=reference, provider=provider).exists():
        logger.warning("Notification pour un paiement inconnu (%s).", provider)
        return HttpResponse(status=404)
    try:
        services.confirm_payment(reference, source=f"notification {provider}")
    except providers.ProviderError:
        # L'agrégateur renverra sa notification ; la réconciliation prendra le relais sinon.
        return HttpResponse(status=503)
    return HttpResponse("OK")


@login_required
def simulated(request, reference):
    """Page de l'agrégateur factice (développement)."""
    if not (settings.DEBUG or getattr(settings, "PAYMENT_ALLOW_SIMULATED", False)):
        raise Http404
    payment = get_object_or_404(
        Payment, reference=reference, provider="simulated", order__client=request.user
    )
    if request.method == "POST" and not payment.is_final:
        outcome = providers.ACCEPTED if request.POST.get("decision") == "accept" else providers.REFUSED
        providers.SimulatedProvider.set_outcome(payment, outcome)
        services.confirm_payment(reference, source="notification simulated")
        return redirect("payments:status", reference=reference)
    return render(request, "paiements/simulation.html", {"payment": payment})
