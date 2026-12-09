import logging

from celery import shared_task

from .exchange import ExchangeRateUnavailable, fetch_market_rate

logger = logging.getLogger(__name__)


@shared_task
def fetch_exchange_rate():
    """Chaque matin : relève le taux CNY → FCFA du marché et le propose à l'agence."""
    try:
        quote = fetch_market_rate()
    except ExchangeRateUnavailable:
        return None
    logger.info("Taux du marché relevé : %s", quote)
    return str(quote.cny_to_xof)
