from django.core.management.base import BaseCommand, CommandError

from apps.backoffice.exchange import ExchangeRateUnavailable, apply_quote, fetch_market_rate


class Command(BaseCommand):
    help = "Relève le taux CNY → FCFA du marché sur Internet (et l'applique avec --appliquer)."

    def add_arguments(self, parser):
        parser.add_argument("--appliquer", action="store_true", help="En faire le taux en vigueur.")

    def handle(self, *args, appliquer=False, **options):
        try:
            quote = fetch_market_rate()
        except ExchangeRateUnavailable as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"Taux du marché : 1 CNY = {quote.cny_to_xof} FCFA ({quote.source})")
        if appliquer:
            apply_quote(quote, user=None)
            self.stdout.write(self.style.SUCCESS("Appliqué : les prix du catalogue sont recalculés."))
