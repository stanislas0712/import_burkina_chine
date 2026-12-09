"""Taux de change CNY → FCFA trouvé automatiquement sur Internet.

Le franc CFA (XOF) a une parité fixe avec l'euro : 1 EUR = 655,957 FCFA.
Il suffit donc du cours EUR → CNY, publié chaque jour ouvré par la Banque
centrale européenne, pour connaître le cours CNY → FCFA :

    1 CNY = 655,957 / (cours EUR → CNY) FCFA

Sources interrogées dans l'ordre (gratuites, sans clé) : Frankfurter (cours
BCE), puis open.er-api.com en secours. Le résultat est enregistré comme une
*proposition* (ExchangeRateQuote) : l'agence décide de l'appliquer ou non.
"""

import json
import logging
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.request import Request, urlopen

from .models import ExchangeRate, ExchangeRateQuote

logger = logging.getLogger(__name__)

XOF_PER_EUR = Decimal("655.957")
TIMEOUT = 10
# Bornes de vraisemblance du cours EUR → CNY : protège contre une réponse aberrante.
EUR_CNY_MIN, EUR_CNY_MAX = Decimal("4"), Decimal("15")


class ExchangeRateUnavailable(Exception):
    """Aucune source n'a donné de cours exploitable."""


def _get_json(url):
    request = Request(url, headers={"User-Agent": "exchange-rate-fetcher/1.0", "Accept": "application/json"})
    # URL fixes en https (SOURCES), jamais fournies par un utilisateur.
    with urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310  # nosec B310
        return json.loads(response.read(100_000).decode("utf-8"))


def _frankfurter():
    data = _get_json("https://api.frankfurter.app/latest?from=EUR&to=CNY")
    return data["rates"]["CNY"], date.fromisoformat(data["date"])


def _open_er_api():
    data = _get_json("https://open.er-api.com/v6/latest/EUR")
    if data.get("result") != "success":
        raise ValueError("réponse en erreur")
    return data["rates"]["CNY"], None


SOURCES = [
    ("Banque centrale européenne (Frankfurter)", _frankfurter),
    ("open.er-api.com", _open_er_api),
]


def cny_to_xof(eur_to_cny: Decimal) -> Decimal:
    return (XOF_PER_EUR / eur_to_cny).quantize(Decimal("0.0001"))


def fetch_market_rate() -> ExchangeRateQuote:
    """Interroge les sources et enregistre le taux du marché ; lève ExchangeRateUnavailable."""
    errors = []
    for name, fetch in SOURCES:
        try:
            raw, market_date = fetch()
            eur_cny = Decimal(str(raw))
        except (OSError, ValueError, KeyError, TypeError, InvalidOperation) as exc:
            errors.append(f"{name} : {exc}")
            continue
        if not EUR_CNY_MIN <= eur_cny <= EUR_CNY_MAX:
            errors.append(f"{name} : cours invraisemblable ({eur_cny})")
            continue
        return ExchangeRateQuote.objects.create(
            cny_to_xof=cny_to_xof(eur_cny),
            eur_to_cny=eur_cny.quantize(Decimal("0.0001")),
            source=name,
            market_date=market_date,
        )
    logger.warning("Taux de change introuvable : %s", " ; ".join(errors))
    raise ExchangeRateUnavailable("Aucune source de taux n'a répondu. Réessayez plus tard.")


def gap_percent(quote, current):
    """Écart en % entre le taux du marché et le taux en vigueur (None s'il manque l'un des deux)."""
    if quote is None or current is None:
        return None
    return ((quote.cny_to_xof - current.cny_to_xof) / current.cny_to_xof * 100).quantize(Decimal("0.1"))


def apply_quote(quote, user) -> ExchangeRate:
    """Le taux du marché devient le taux en vigueur (les prix sont alors recalculés)."""
    day = quote.market_date or quote.fetched_at.date()
    return ExchangeRate.objects.create(
        cny_to_xof=quote.cny_to_xof,
        source=quote.source[:100],
        note=f"Taux du marché du {day:%d/%m/%Y}",
        created_by=user,
    )
