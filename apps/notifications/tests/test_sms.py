"""SMS : codes de connexion, suivi de commande, préférence du client, reprises."""

import pytest
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured

from apps.commandes import services as order_services
from apps.commandes.models import Order
from apps.comptes.models import User
from apps.comptes.otp import request_otp
from apps.notifications import gateways, services
from apps.notifications.models import SmsLog

OS = Order.Status


@pytest.fixture(autouse=True)
def _clean_cache():
    cache.clear()


@pytest.fixture
def shopper(db):
    return User.objects.create_user(phone="+22670950001")


@pytest.fixture
def order(shopper):
    return Order.objects.create(
        client=shopper,
        contact_name="Awa",
        contact_phone="+22670950099",
        subtotal_xof=20_000,
        total_xof=20_000,
        deposit_xof=12_000,
    )


@pytest.fixture
def sent(monkeypatch):
    """Remplace la passerelle console par un faux qui garde les SMS envoyés."""
    outbox = []

    def send(self, phone, message):
        outbox.append((phone, message))
        return gateways.SendResult(provider_id=f"id-{len(outbox)}")

    monkeypatch.setattr(gateways.ConsoleGateway, "send", send)
    return outbox


def test_login_code_is_sent_but_never_stored(db, sent, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        code = request_otp("+22670950002")
    assert sent == [("+22670950002", f"Votre code de connexion : {code}. Il expire dans 5 minutes.")]
    log = SmsLog.objects.get()
    assert log.kind == "otp" and log.status == "sent"
    assert code not in log.content and "70950002" not in log.phone_masked


def test_each_key_step_of_an_order_sends_an_sms(order, sent, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        for status in (OS.DEPOSIT_PAID, OS.SENT_TO_SUPPLIER, OS.PURCHASED, OS.SHIPPED, OS.ARRIVED):
            order_services.change_status(order, status)
    texts = [message for _, message in sent]
    assert len(texts) == 4  # rien pour « transmise à la fournisseuse »
    assert "acompte de 12 000 FCFA reçu" in texts[0]
    assert "solde de 8 000 FCFA" in texts[-1]
    assert {phone for phone, _ in sent} == {"+22670950001"}  # numéro du compte, vérifié par code


@pytest.mark.parametrize(
    ("method", "expected"), [("pickup", "prête au retrait"), ("home", "en cours de livraison")]
)
def test_balance_paid_message_depends_on_delivery(order, method, expected):
    order.delivery_method = method
    assert expected in services.order_message(order, "balance_paid")


def test_client_can_turn_off_order_sms_but_still_gets_login_codes(
    client, shopper, order, sent, django_capture_on_commit_callbacks
):
    client.force_login(shopper)
    client.post("/compte/sms/", {})
    shopper.refresh_from_db()
    assert shopper.sms_notifications is False
    with django_capture_on_commit_callbacks(execute=True):
        order_services.change_status(order, OS.DEPOSIT_PAID)
        request_otp(shopper.phone)
    assert len(sent) == 1 and "code de connexion" in sent[0][1]
    assert SmsLog.objects.filter(kind="order", status="skipped").exists()
    client.post("/compte/sms/", {"sms_notifications": "on"})
    shopper.refresh_from_db()
    assert shopper.sms_notifications is True


def test_sms_preferences_require_login_and_post(client, db):
    assert client.post("/compte/sms/", {}).status_code == 302
    client.force_login(User.objects.create_user(phone="+22670950003"))
    assert client.get("/compte/sms/").status_code == 405


def test_failed_sms_is_retried_then_sent(order, monkeypatch, django_capture_on_commit_callbacks):
    calls = []

    def flaky(self, phone, message):
        calls.append(1)
        if len(calls) < 3:
            raise gateways.GatewayError("réseau")
        return gateways.SendResult(provider_id="ok")

    monkeypatch.setattr(gateways.ConsoleGateway, "send", flaky)
    with django_capture_on_commit_callbacks(execute=True):
        log = services.queue_sms("+22670950001", "Bonjour", kind="order", order=order)
    log.refresh_from_db()
    assert log.status == "sent" and log.attempts == 3 and log.error == ""


def test_sms_is_abandoned_after_too_many_failures(order, monkeypatch, django_capture_on_commit_callbacks):
    def down(self, phone, message):
        raise gateways.GatewayError("panne")

    monkeypatch.setattr(gateways.ConsoleGateway, "send", down)
    with django_capture_on_commit_callbacks(execute=True):
        log = services.queue_sms("+22670950001", "Bonjour", kind="order", order=order)
    log.refresh_from_db()
    assert log.status == "failed" and log.attempts == 7 and log.error == "panne"


def test_orange_gateway_requires_its_keys(settings):
    settings.ORANGE_SMS_CLIENT_ID = ""
    with pytest.raises(ImproperlyConfigured):
        gateways.get_gateway("orange")


def test_orange_gateway_gets_a_token_once_then_sends(settings, monkeypatch):
    settings.ORANGE_SMS_CLIENT_ID = "id"
    settings.ORANGE_SMS_CLIENT_SECRET = "secret"
    settings.ORANGE_SMS_SENDER = "+22600000000"
    requests = []

    def fake_call(self, request):
        requests.append(request)
        if request.full_url.endswith("/oauth/v3/token"):
            return 200, {"access_token": "tok", "expires_in": 3600}
        return 201, {"outboundSMSMessageRequest": {"resourceURL": "https://api/x/requests/abc123"}}

    monkeypatch.setattr(gateways.OrangeSmsGateway, "_call", fake_call)
    gateway = gateways.get_gateway("orange")
    assert gateway.send("+22670950001", "Bonjour").provider_id == "abc123"
    gateway.send("+22670950001", "Encore")
    token_calls = [r for r in requests if r.full_url.endswith("/oauth/v3/token")]
    assert len(token_calls) == 1  # jeton gardé en cache
    sms = requests[-1]
    assert sms.full_url == "https://api.orange.com/smsmessaging/v1/outbound/tel%3A%2B22600000000/requests"
    assert sms.headers["Authorization"] == "Bearer tok"
    assert b'"address": "tel:+22670950001"' in sms.data


def test_sms_admin_is_read_only(client, db):
    from apps.comptes.tests.outils import login_team

    login_team(client, User.objects.create_superuser(phone="+22670950009", password="pw-solide-123"))
    assert client.get("/admin/notifications/smslog/").status_code == 200
    assert client.get("/admin/notifications/smslog/add/").status_code == 403
