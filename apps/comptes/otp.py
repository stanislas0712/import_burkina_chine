"""Connexion des clients par code OTP envoyé par SMS.

Limites (cahier des charges, § 5) : un code expire après OTP_TTL, au plus
OTP_MAX_ATTEMPTS essais par code, au plus OTP_MAX_SENDS envois par numéro et par
adresse IP sur OTP_SEND_WINDOW.
"""

import hashlib
import hmac
import ipaddress
import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db.models import F
from django.utils import timezone

from . import telephone
from .models import PhoneOTP

logger = logging.getLogger(__name__)

OTP_TTL = timedelta(minutes=5)
OTP_MAX_ATTEMPTS = 5
OTP_MAX_SENDS = 3
OTP_SEND_WINDOW = 600  # secondes


class OTPError(Exception):
    pass


def normalize_phone(raw: str, region: str | None = None) -> str:
    """Numéro mobile réel du Burkina ou d'un pays voisin, au format international."""
    try:
        return telephone.normalize_phone(raw, region)
    except telephone.PhoneError as exc:
        raise OTPError(str(exc)) from exc


def _hash(phone: str, code: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), f"{phone}:{code}".encode(), hashlib.sha256).hexdigest()


def _hit_limit(key: str, limit: int = OTP_MAX_SENDS, window: int = OTP_SEND_WINDOW) -> bool:
    """Incrémente le compteur ; True si la limite d'envois est dépassée."""
    cache.add(key, 0, window)
    try:
        count = cache.incr(key)
    except ValueError:
        cache.set(key, 1, window)
        count = 1
    return count > limit


def ip_bucket(ip: str) -> str:
    """Clé de limitation d'une adresse : l'IPv4 telle quelle, l'IPv6 par réseau /64.

    Un abonné IPv6 reçoit tout un /64 : sans regroupement, il changerait d'adresse
    à chaque demande et ne serait jamais limité.
    """
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if address.version == 6:
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


def request_otp(phone: str, ip: str | None = None) -> str:
    """Crée et envoie un code. Renvoie le code (affiché uniquement en développement)."""
    if (ip and _hit_limit(f"otp-send:ip:{ip_bucket(ip)}")) or _hit_limit(f"otp-send:phone:{phone}"):
        raise OTPError("Trop de codes demandés. Réessayez dans 10 minutes.")
    # Plafond global : borne la facture SMS si des milliers de numéros et d'adresses
    # sont utilisés à la fois (fraude « SMS pumping »).
    if _hit_limit("otp-send:global", settings.OTP_GLOBAL_HOURLY_MAX, 3600):
        logger.warning(
            "Plafond global d'envoi de codes SMS atteint (%s par heure).", settings.OTP_GLOBAL_HOURLY_MAX
        )
        raise OTPError("Service momentanément saturé. Réessayez dans quelques minutes.")
    code = f"{secrets.randbelow(1_000_000):06d}"
    PhoneOTP.objects.filter(phone=phone, used_at__isnull=True).update(used_at=timezone.now())
    PhoneOTP.objects.create(phone=phone, code_hash=_hash(phone, code), expires_at=timezone.now() + OTP_TTL)

    from apps.notifications.models import SmsLog
    from apps.notifications.services import queue_sms

    queue_sms(
        phone,
        f"Votre code de connexion : {code}. Il expire dans 5 minutes.",
        kind=SmsLog.Kind.OTP,
        sensitive=True,
    )
    return code


def verify_otp(phone: str, code: str) -> bool:
    otp = PhoneOTP.objects.filter(phone=phone, used_at__isnull=True).first()
    if otp is None or otp.expires_at < timezone.now():
        raise OTPError("Code expiré. Demandez un nouveau code.")
    # L'essai est compté par un UPDATE conditionnel : même envoyées au même instant,
    # deux requêtes ne peuvent pas dépasser OTP_MAX_ATTEMPTS ni utiliser deux fois le code.
    counted = PhoneOTP.objects.filter(pk=otp.pk, used_at__isnull=True, attempts__lt=OTP_MAX_ATTEMPTS).update(
        attempts=F("attempts") + 1
    )
    if not counted:
        raise OTPError("Trop d'essais. Demandez un nouveau code.")
    if not hmac.compare_digest(otp.code_hash, _hash(phone, (code or "").strip())):
        return False
    return bool(PhoneOTP.objects.filter(pk=otp.pk, used_at__isnull=True).update(used_at=timezone.now()))
