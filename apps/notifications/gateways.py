"""Passerelles SMS, choisies par le réglage SMS_GATEWAY (console, orange)."""

import base64
import json
import logging
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured

from apps.comptes.confidentialite import mask_phone

logger = logging.getLogger(__name__)


class GatewayError(Exception):
    """Envoi impossible pour l'instant (réseau, quota, panne) : à réessayer."""


@dataclass
class SendResult:
    provider_id: str = ""
    cost: str = ""


class ConsoleGateway:
    """Développement : le SMS est écrit dans le journal, numéro masqué.

    Le texte n'apparaît qu'avec OTP_SHOW_CODE (développement local), car il peut contenir un code.
    """

    name = "console"

    def send(self, phone: str, message: str) -> SendResult:
        shown = message if settings.OTP_SHOW_CODE else "[contenu masqué]"
        logger.info("SMS à %s : %s", mask_phone(phone), shown)
        return SendResult(provider_id="console")


class OrangeSmsGateway:
    """Orange SMS API (developer.orange.com) : jeton OAuth2, puis envoi d'un SMS.

    Adresses et format à confirmer avec le contrat Orange Burkina au moment du branchement.
    """

    name = "orange"
    TIMEOUT = 15
    TOKEN_CACHE_KEY = "sms-orange-token"

    def __init__(self):
        self.client_id = settings.ORANGE_SMS_CLIENT_ID
        self.client_secret = settings.ORANGE_SMS_CLIENT_SECRET
        self.sender = settings.ORANGE_SMS_SENDER  # numéro expéditeur au format +226…
        self.base_url = settings.ORANGE_SMS_BASE_URL.rstrip("/")
        if not (self.client_id and self.client_secret and self.sender):
            raise ImproperlyConfigured(
                "ORANGE_SMS_CLIENT_ID, ORANGE_SMS_CLIENT_SECRET et ORANGE_SMS_SENDER sont requis."
            )

    def _call(self, request):
        try:
            with urlopen(request, timeout=self.TIMEOUT) as response:  # noqa: S310  # nosec B310 (URL fixe https)
                return response.status, json.loads(response.read(100_000).decode("utf-8") or "{}")
        except HTTPError as exc:
            raise GatewayError(f"Orange SMS : HTTP {exc.code}") from exc
        except (URLError, TimeoutError, ValueError) as exc:
            raise GatewayError(f"Orange SMS injoignable : {exc.__class__.__name__}") from exc

    def _token(self) -> str:
        token = cache.get(self.TOKEN_CACHE_KEY)
        if token:
            return token
        credentials = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        request = Request(
            f"{self.base_url}/oauth/v3/token",
            data=urlencode({"grant_type": "client_credentials"}).encode(),
            headers={"Authorization": f"Basic {credentials}", "Accept": "application/json"},
            method="POST",
        )
        _, data = self._call(request)
        token = data.get("access_token")
        if not token:
            raise GatewayError("Orange SMS : jeton absent.")
        cache.set(self.TOKEN_CACHE_KEY, token, max(60, int(data.get("expires_in", 3600)) - 60))
        return token

    def send(self, phone: str, message: str) -> SendResult:
        sender = f"tel:{self.sender}"
        body = {
            "outboundSMSMessageRequest": {
                "address": f"tel:{phone}",
                "senderAddress": sender,
                "senderName": settings.SITE_NAME[:11],
                "outboundSMSTextMessage": {"message": message},
            }
        }
        request = Request(
            f"{self.base_url}/smsmessaging/v1/outbound/{quote(sender, safe='')}/requests",
            data=json.dumps(body).encode(),
            headers={
                "Authorization": f"Bearer {self._token()}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        status, data = self._call(request)
        if status not in (200, 201):
            raise GatewayError(f"Orange SMS : réponse {status}")
        resource = (data.get("outboundSMSMessageRequest") or {}).get("resourceURL", "")
        return SendResult(provider_id=resource.rsplit("/", 1)[-1][:120])


GATEWAYS = {"console": ConsoleGateway, "orange": OrangeSmsGateway}


def get_gateway(name: str | None = None):
    name = name or settings.SMS_GATEWAY
    try:
        return GATEWAYS[name]()
    except KeyError as exc:
        raise ImproperlyConfigured(f"SMS_GATEWAY inconnu : {name}") from exc
