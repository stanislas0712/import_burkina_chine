from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .models import User
from .net import client_ip
from .otp import OTPError, normalize_phone, request_otp, verify_otp
from .telephone import phone_countries

SESSION_PHONE = "otp_phone"
SESSION_NEXT = "otp_next"


def _safe_next(request, url):
    if url and url_has_allowed_host_and_scheme(url, {request.get_host()}, request.is_secure()):
        return url
    return "/"


def _can_use_sms_login(user) -> bool:
    """Le code SMS ne suffit que pour un client : jamais pour l'équipe ni la fournisseuse."""
    return user.role == User.Role.CLIENT and not user.is_staff and not user.is_superuser


def login_phone(request):
    """Étape 1 : le client saisit son numéro, on lui envoie un code."""
    if request.user.is_authenticated:
        return redirect(_safe_next(request, request.GET.get("next")))
    error = None
    phone_input = ""
    country = "BF"
    if request.method == "POST":
        phone_input = request.POST.get("phone", "")
        country = request.POST.get("country", "")
        try:
            phone = normalize_phone(phone_input, country)
            code = request_otp(phone, ip=client_ip(request))
        except OTPError as exc:
            error = str(exc)
        else:
            request.session[SESSION_PHONE] = phone
            request.session[SESSION_NEXT] = _safe_next(request, request.POST.get("next"))
            if settings.OTP_SHOW_CODE:
                messages.info(request, f"Mode développement : votre code est {code}.")
            return redirect("accounts:login_code")
    return render(
        request,
        "comptes/login_phone.html",
        {
            "error": error,
            "phone": phone_input,
            "next": request.GET.get("next", ""),
            "countries": phone_countries(),
            "country": request.POST.get("country", "BF"),
        },
    )


def login_code(request):
    """Étape 2 : le client saisit le code reçu par SMS."""
    phone = request.session.get(SESSION_PHONE)
    if not phone:
        return redirect("accounts:login")
    error = None
    if request.method == "POST":
        try:
            ok = verify_otp(phone, request.POST.get("code", ""))
        except OTPError as exc:
            error = str(exc)
        else:
            if ok:
                user, _ = User.objects.get_or_create(phone=phone, defaults={"role": User.Role.CLIENT})
                if not _can_use_sms_login(user):
                    # Équipe et fournisseuse : mot de passe obligatoire. Même message qu'un
                    # mauvais code, pour ne pas révéler quels numéros leur appartiennent.
                    error = "Code incorrect."
                elif not user.is_active:
                    error = "Ce compte est désactivé."
                else:
                    next_url = request.session.get(SESSION_NEXT, "/")
                    cart = request.session.get("cart")
                    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
                    if cart:  # le panier du visiteur suit le client après connexion
                        request.session["cart"] = cart
                    messages.success(request, "Vous êtes connecté.")
                    return redirect(next_url)
            else:
                error = "Code incorrect."
    return render(request, "comptes/login_code.html", {"phone": phone, "error": error})


@require_POST
def logout_view(request):
    logout(request)
    return redirect("/")


@login_required
@require_POST
def sms_preferences(request):
    """Le client active ou coupe les SMS de suivi de commande (les codes de connexion restent envoyés)."""
    enabled = request.POST.get("sms_notifications") == "on"
    request.user.sms_notifications = enabled
    request.user.save(update_fields=["sms_notifications"])
    messages.success(request, "SMS de suivi activés." if enabled else "SMS de suivi désactivés.")
    return redirect("orders:list")
