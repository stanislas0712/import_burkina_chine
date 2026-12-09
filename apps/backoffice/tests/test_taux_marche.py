"""Taux CNY → FCFA relevé sur Internet, proposé puis appliqué par l'agence."""

import json
from decimal import Decimal
from unittest import mock

import pytest

from apps.backoffice import exchange
from apps.backoffice.models import ExchangeRate, ExchangeRateQuote
from apps.comptes.models import User
from apps.comptes.tests.outils import login_team


class FakeResponse:
    def __init__(self, payload):
        self.body = json.dumps(payload).encode()

    def read(self, _size=-1):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def fake_urlopen(responses):
    """responses : {fragment d'URL: payload JSON ou exception}."""

    def _open(request, timeout):
        for fragment, answer in responses.items():
            if fragment in request.full_url:
                if isinstance(answer, Exception):
                    raise answer
                return FakeResponse(answer)
        raise OSError("URL inattendue")

    return _open


FRANKFURTER_OK = {"amount": 1.0, "base": "EUR", "date": "2026-12-04", "rates": {"CNY": 7.2}}


def make_quote(rate="91.1051"):
    return ExchangeRateQuote.objects.create(cny_to_xof=Decimal(rate), eur_to_cny=Decimal("7.2"), source="BCE")


@pytest.fixture
def admin_client(client, db):
    return login_team(client, User.objects.create_superuser(phone="+22670000098", password="s3cret-pass"))


def test_cny_to_xof_uses_the_fixed_euro_parity():
    assert exchange.cny_to_xof(Decimal("7.2")) == Decimal("91.1051")


@pytest.mark.django_db
def test_fetch_saves_a_proposal_without_touching_the_rate_in_force():
    with mock.patch.object(exchange, "urlopen", fake_urlopen({"frankfurter": FRANKFURTER_OK})):
        quote = exchange.fetch_market_rate()
    assert quote.cny_to_xof == Decimal("91.1051")
    assert quote.market_date.isoformat() == "2026-12-04"
    assert "européenne" in quote.source
    assert ExchangeRate.objects.count() == 0


@pytest.mark.django_db
def test_fetch_falls_back_to_the_second_source():
    responses = {
        "frankfurter": OSError("hors ligne"),
        "open.er-api": {"result": "success", "rates": {"CNY": 8.0}},
    }
    with mock.patch.object(exchange, "urlopen", fake_urlopen(responses)):
        quote = exchange.fetch_market_rate()
    assert quote.source == "open.er-api.com"
    assert quote.cny_to_xof == Decimal("81.9946")


@pytest.mark.django_db
def test_absurd_or_missing_rates_are_refused():
    responses = {
        "frankfurter": {"date": "2026-12-04", "rates": {"CNY": 7200}},
        "open.er-api": {"result": "error"},
    }
    with mock.patch.object(exchange, "urlopen", fake_urlopen(responses)):
        with pytest.raises(exchange.ExchangeRateUnavailable):
            exchange.fetch_market_rate()
    assert ExchangeRateQuote.objects.count() == 0


@pytest.mark.django_db
def test_admin_shows_market_rate_and_gap(admin_client):
    ExchangeRate.objects.create(cny_to_xof=Decimal("84.5"))
    make_quote()
    html = admin_client.get("/admin/backoffice/exchangerate/").content.decode()
    assert "1 CNY = 91,1051 FCFA" in html
    assert "+7,8 %" in html
    assert "Appliquer le taux du marché" in html


@pytest.mark.django_db
def test_apply_makes_the_market_rate_the_rate_in_force(admin_client):
    quote = ExchangeRateQuote.objects.create(
        cny_to_xof=Decimal("91.1051"), eur_to_cny=Decimal("7.2"), source="BCE"
    )
    response = admin_client.post(f"/admin/backoffice/exchangerate/marche/{quote.pk}/appliquer/")
    assert response.status_code == 302
    current = ExchangeRate.current()
    assert current.cny_to_xof == Decimal("91.1051")
    assert current.created_by.phone == "+22670000098"


@pytest.mark.django_db
def test_apply_requires_post_and_staff(admin_client, client):
    quote = ExchangeRateQuote.objects.create(
        cny_to_xof=Decimal("91"), eur_to_cny=Decimal("7.2"), source="BCE"
    )
    url = f"/admin/backoffice/exchangerate/marche/{quote.pk}/appliquer/"
    assert admin_client.get(url).status_code == 405
    client.logout()
    assert client.post(url).status_code == 302  # renvoyé vers la connexion admin
    assert ExchangeRate.objects.count() == 0


@pytest.mark.django_db
def test_refresh_button_reports_failure(admin_client):
    with mock.patch.object(exchange, "urlopen", fake_urlopen({})):
        response = admin_client.post("/admin/backoffice/exchangerate/marche/actualiser/", follow=True)
    assert "Aucune source de taux" in response.content.decode()
