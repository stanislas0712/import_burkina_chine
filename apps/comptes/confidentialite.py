"""Confidentialité des données des clients et de la fournisseuse.

- les numéros de téléphone ne sont jamais écrits en entier dans les journaux ;
- les pages personnelles ne sont gardées en cache ni par le navigateur (téléphones
  et cybercafés partagés) ni par un proxy, et ne sont pas indexées ;
- les codes SMS expirés sont supprimés (minimisation des données, loi burkinabè
  sur la protection des données personnelles).
"""

from datetime import timedelta

import phonenumbers
from django.conf import settings
from django.utils import timezone
from django.utils.cache import add_never_cache_headers

# Préfixes d'URL des pages qui contiennent des données personnelles ou de gestion
# (l'administration s'y ajoute, à son adresse réglée par ADMIN_URL).
PRIVATE_PREFIXES = ("/compte/", "/commande/", "/panier/", "/connexion/", "/fournisseuse/", "/paiement/")

OTP_RETENTION = timedelta(days=1)


def mask_phone(phone: str) -> str:
    """« +22670123456 » → « +226 •• •• •• 56 » : assez pour le support, jamais le numéro entier."""
    phone = (phone or "").strip()
    if len(phone) < 6:
        return "••"
    country = ""
    if phone.startswith("+"):
        try:
            country = f"+{phonenumbers.parse(phone).country_code}"
        except phonenumbers.NumberParseException:
            country = phone[:4]
    return f"{country} •• •• •• {phone[-2:]}".strip()


def axes_client_str(username, ip_address, user_agent, path_info, request) -> str:
    """Texte des journaux de django-axes : numéro masqué, jamais en entier."""
    return f"{{phone: {mask_phone(username)}, ip: {ip_address}, path: {path_info}}}"


class PrivatePagesMiddleware:
    """Pas de cache ni d'indexation pour les pages personnelles et toute page d'un utilisateur connecté."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        user = getattr(request, "user", None)
        prefixes = (*PRIVATE_PREFIXES, f"/{settings.ADMIN_URL}")
        private = request.path.startswith(prefixes) or (user is not None and user.is_authenticated)
        if private:
            add_never_cache_headers(response)
            response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0, private"
            response["X-Robots-Tag"] = "noindex, nofollow"
        return response


def purge_expired_otps(now=None) -> int:
    """Supprime les codes SMS de plus de 24 h. Renvoie le nombre supprimé."""
    from .models import PhoneOTP

    limit = (now or timezone.now()) - OTP_RETENTION
    deleted, _ = PhoneOTP.objects.filter(created_at__lt=limit).delete()
    return deleted
