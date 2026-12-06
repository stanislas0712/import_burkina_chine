"""Agrégateurs de paiement Mobile Money.

Chaque fournisseur sait :
- `initiate(payment, urls)` : créer le paiement chez l'agrégateur, renvoyer l'adresse
  où envoyer le client ;
- `check(payment)` : demander à l'agrégateur, de serveur à serveur, l'état réel du
  paiement (c'est ce résultat, et lui seul, qui valide un paiement) ;
- `notification_reference(request)` : lire et authentifier une notification reçue.

Le fournisseur est choisi par le réglage PAYMENT_PROVIDER (cinetpay, simulated).
"""

import hashlib
import hmac
import json
import logging
from dataclasses import dataclass, field
from urllib.error import URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured

logger = logging.getLogger(__name__)

ACCEPTED, REFUSED, PENDING = "accepted", "refused", "pending"
SENSITIVE_KEYS = {"apikey", "api_key", "secret", "secret_key", "site_id", "token", "password"}


class ProviderError(Exception):
    """L'agrégateur est injoignable ou répond de façon inattendue."""


class NotificationRejected(Exception):
    """Notification non authentique ou incomplète."""


@dataclass
class CheckResult:
    status: str  # ACCEPTED, REFUSED ou PENDING
    amount_xof: int | None = None
    currency: str = ""
    operator: str = ""
    provider_reference: str = ""
    message: str = ""
    raw: dict = field(default_factory=dict)


def sanitize(data):
    """Copie de la réponse sans clé, jeton ni identifiant de compte marchand."""
    if isinstance(data, dict):
        return {k: ("•••" if k.lower() in SENSITIVE_KEYS else sanitize(v)) for k, v in data.items()}
    if isinstance(data, list):
        return [sanitize(v) for v in data]
    return data


def operator_from_method(method: str) -> str:
    method = (method or "").upper()
    if method.startswith("OM") or "ORANGE" in method:
        return "orange"
    if "MOOV" in method or method.startswith("FLOOZ"):
        return "moov"
    return ""


class CinetPayProvider:
    """CinetPay, API v2 (https://api-checkout.cinetpay.com/v2/)."""

    name = "cinetpay"
    TIMEOUT = 15
    # Champs concaténés, dans cet ordre, pour le jeton HMAC (en-tête x-token) des notifications.
    # À confirmer avec la documentation CinetPay lors des essais en environnement de test.
    HMAC_FIELDS = (
        "cpm_site_id",
        "cpm_trans_id",
        "cpm_trans_date",
        "cpm_amount",
        "cpm_currency",
        "signature",
        "payment_method",
        "cel_phone_num",
        "cpm_phone_prefixe",
        "cpm_language",
        "cpm_version",
        "cpm_payment_config",
        "cpm_page_action",
        "cpm_custom",
        "cpm_designation",
        "cpm_error_message",
    )

    def __init__(self):
        self.api_key = settings.CINETPAY_API_KEY
        self.site_id = settings.CINETPAY_SITE_ID
        self.secret_key = settings.CINETPAY_SECRET_KEY
        self.base_url = settings.CINETPAY_BASE_URL.rstrip("/")
        if not (self.api_key and self.site_id and self.secret_key):
            raise ImproperlyConfigured(
                "CINETPAY_API_KEY, CINETPAY_SITE_ID et CINETPAY_SECRET_KEY sont requis."
            )

    def _post(self, path, payload):
        body = json.dumps({"apikey": self.api_key, "site_id": self.site_id, **payload}).encode()
        request = Request(
            f"{self.base_url}{path}",
            data=body,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.TIMEOUT) as response:  # noqa: S310  # nosec B310 (URL fixe https)
                return json.loads(response.read(200_000).decode("utf-8"))
        except (URLError, TimeoutError, ValueError) as exc:
            raise ProviderError(f"CinetPay injoignable : {exc.__class__.__name__}") from exc

    def initiate(self, payment, urls):
        order = payment.order
        data = self._post(
            "/payment",
            {
                "transaction_id": payment.reference,
                "amount": payment.amount_xof,
                "currency": "XOF",
                # Lettres, chiffres et espaces : l'agrégateur refuse certains caractères spéciaux.
                "description": f"{payment.get_kind_display()} commande {order.number.replace('-', ' ')}",
                "notify_url": urls["notify"],
                "return_url": urls["return"],
                "channels": "MOBILE_MONEY",
                "lang": "fr",
                "metadata": order.number,
            },
        )
        payment.raw_response = {"initiate": sanitize(data)}
        if str(data.get("code")) != "201" or not (data.get("data") or {}).get("payment_url"):
            raise ProviderError(f"Paiement refusé par CinetPay : {data.get('message') or data.get('code')}")
        payment.provider_reference = str(data["data"].get("payment_token", ""))[:100]
        return data["data"]["payment_url"]

    def check(self, payment):
        data = self._post("/payment/check", {"transaction_id": payment.reference})
        info = data.get("data") or {}
        status = str(info.get("status", "")).upper()
        if status == "ACCEPTED":
            result = ACCEPTED
        elif status == "REFUSED" or str(data.get("code")) in {"600", "627"}:
            result = REFUSED
        else:
            result = PENDING
        try:
            amount = int(float(info.get("amount")))
        except (TypeError, ValueError):
            amount = None
        return CheckResult(
            status=result,
            amount_xof=amount,
            currency=str(info.get("currency", "")),
            operator=operator_from_method(info.get("payment_method", "")),
            provider_reference=str(info.get("operator_id") or "")[:100],
            message=str(data.get("message", ""))[:255],
            raw=sanitize(data),
        )

    def expected_token(self, data) -> str:
        message = "".join(str(data.get(name, "")) for name in self.HMAC_FIELDS)
        return hmac.new(self.secret_key.encode(), message.encode(), hashlib.sha256).hexdigest()

    def notification_reference(self, request):
        data = request.POST
        token = request.headers.get("x-token", "")
        if not token or not hmac.compare_digest(token, self.expected_token(data)):
            raise NotificationRejected("Jeton x-token absent ou invalide.")
        if data.get("cpm_site_id") != str(self.site_id):
            raise NotificationRejected("Site inconnu.")
        reference = data.get("cpm_trans_id", "")
        if not reference:
            raise NotificationRejected("Référence absente.")
        return reference


class SimulatedProvider:
    """Agrégateur factice pour le développement et les tests.

    Le client est envoyé sur une page locale où il accepte ou refuse le paiement ;
    le résultat est ensuite lu par `check`, exactement comme chez un vrai agrégateur.
    """

    name = "simulated"

    def __init__(self):
        if not settings.DEBUG and not getattr(settings, "PAYMENT_ALLOW_SIMULATED", False):
            raise ImproperlyConfigured("Le paiement simulé est réservé au développement.")

    @staticmethod
    def _key(reference):
        return f"paiement-simule:{reference}"

    @classmethod
    def set_outcome(cls, payment, status, amount=None):
        cache.set(
            cls._key(payment.reference), {"status": status, "amount": amount or payment.amount_xof}, 86400
        )

    def initiate(self, payment, urls):
        from django.urls import reverse

        return reverse("payments:simulated", args=[payment.reference])

    def check(self, payment):
        outcome = cache.get(self._key(payment.reference))
        if outcome is None:
            return CheckResult(status=PENDING, raw={"simulated": "pending"})
        return CheckResult(
            status=outcome["status"],
            amount_xof=outcome["amount"],
            currency="XOF",
            operator=payment.operator,
            provider_reference=f"SIM-{payment.reference}",
            raw={"simulated": outcome["status"]},
        )

    def notification_reference(self, request):
        reference = request.POST.get("reference", "")
        if not reference:
            raise NotificationRejected("Référence absente.")
        return reference


PROVIDERS = {"cinetpay": CinetPayProvider, "simulated": SimulatedProvider}


def get_provider(name: str | None = None):
    name = name or settings.PAYMENT_PROVIDER
    try:
        return PROVIDERS[name]()
    except KeyError as exc:
        raise ImproperlyConfigured(f"PAYMENT_PROVIDER inconnu : {name}") from exc
