"""Paiements Mobile Money : parcours, notifications, anomalies, avoirs, remboursements."""

from datetime import timedelta

import pytest
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone

from apps.commandes.models import Order, OrderStatusLog
from apps.comptes.models import User
from apps.journal.models import AuditLog
from apps.paiements import providers, services
from apps.paiements.models import Credit, Payment

OS = Order.Status
PS = Payment.Status


@pytest.fixture(autouse=True)
def _clean_cache():
    cache.clear()


@pytest.fixture
def shopper(db):
    return User.objects.create_user(phone="+22670900001")


@pytest.fixture
def order(shopper):
    return Order.objects.create(
        client=shopper,
        contact_name="Awa",
        contact_phone=shopper.phone,
        subtotal_xof=20_003,
        total_xof=20_003,
        deposit_xof=12_001,
    )


@pytest.fixture
def logged(client, shopper):
    client.force_login(shopper)
    return client


def _start(client, order, operator="orange"):
    return client.post(f"/paiement/commande/{order.number}/", {"operator": operator})


def _pending(order):
    return order.payments.get(status=PS.PENDING)


def _notify(client, payment):
    return client.post("/paiement/notification/simulated/", {"reference": payment.reference})


# --- Parcours nominal ------------------------------------------------------------


def test_deposit_flow_with_simulated_provider(logged, order):
    response = _start(logged, order)
    payment = _pending(order)
    assert response.status_code == 302 and response.url == f"/paiement/simulation/{payment.reference}/"
    assert payment.kind == Payment.Kind.DEPOSIT and payment.operator == "orange"
    assert payment.amount_xof == 12_005  # arrondi au multiple de 5 supérieur
    page = logged.get(f"/paiement/{payment.reference}/")
    assert "en cours de confirmation" in page.content.decode()

    logged.post(f"/paiement/simulation/{payment.reference}/", {"decision": "accept"})
    payment.refresh_from_db()
    order.refresh_from_db()
    assert payment.status == PS.SUCCEEDED and payment.paid_at
    assert order.status == OS.DEPOSIT_PAID
    assert "reçu" in logged.get(f"/paiement/{payment.reference}/").content.decode()


def test_balance_is_paid_when_the_order_has_arrived(logged, order):
    order.status = OS.ARRIVED
    order.save()
    _start(logged, order)
    payment = _pending(order)
    assert payment.kind == Payment.Kind.BALANCE and payment.amount_xof == 8_005
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED)
    _notify(logged, payment)
    order.refresh_from_db()
    assert order.status == OS.BALANCE_PAID


def test_nothing_to_pay_outside_deposit_and_balance_steps(logged, order):
    order.status = OS.SHIPPED
    order.save()
    response = _start(logged, order)
    assert response.status_code == 302
    assert not order.payments.exists()


# --- Le retour navigateur ne valide rien --------------------------------------------


def test_browser_return_never_validates_a_payment(logged, order):
    _start(logged, order)
    payment = _pending(order)
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED)  # payé chez l'agrégateur
    logged.get(f"/paiement/{payment.reference}/")
    logged.post(f"/paiement/{payment.reference}/")  # retour en POST de l'agrégateur
    payment.refresh_from_db()
    order.refresh_from_db()
    assert payment.status == PS.PENDING and order.status == OS.PENDING_DEPOSIT


def test_return_in_post_switches_to_get_to_keep_the_session(client, logged, order):
    _start(logged, order)
    payment = _pending(order)
    response = client.post(f"/paiement/{payment.reference}/", {"transaction_id": payment.reference})
    assert response.status_code == 302 and response.url == f"/paiement/{payment.reference}/"


# --- Notifications : rejeu, montant faux, refus -----------------------------------------


def test_replayed_notification_credits_only_once(logged, order):
    _start(logged, order)
    payment = _pending(order)
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED)
    for _ in range(3):
        assert _notify(logged, payment).status_code == 200
    assert OrderStatusLog.objects.filter(order=order, to_status=OS.DEPOSIT_PAID).count() == 1
    assert AuditLog.objects.filter(action="payment", changes__status__1=PS.SUCCEEDED).count() == 1
    assert Credit.balance(order.client) == 0


def test_wrong_amount_is_an_anomaly_not_a_payment(logged, order):
    _start(logged, order)
    payment = _pending(order)
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED, amount=100)
    _notify(logged, payment)
    payment.refresh_from_db()
    order.refresh_from_db()
    assert payment.status == PS.FAILED and "Anomalie" in payment.failure_reason
    assert order.status == OS.PENDING_DEPOSIT


def test_refused_payment_leaves_the_order_waiting(logged, order):
    _start(logged, order)
    payment = _pending(order)
    logged.post(f"/paiement/simulation/{payment.reference}/", {"decision": "refuse"})
    payment.refresh_from_db()
    order.refresh_from_db()
    assert payment.status == PS.FAILED and order.status == OS.PENDING_DEPOSIT
    assert "pas abouti" in logged.get(f"/paiement/{payment.reference}/").content.decode()


def test_second_successful_payment_becomes_a_credit(logged, order):
    _start(logged, order)
    _start(logged, order)
    first, second = order.payments.order_by("created_at")
    for payment in (first, second):
        providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED)
        _notify(logged, payment)
    order.refresh_from_db()
    assert order.status == OS.DEPOSIT_PAID
    assert Credit.balance(order.client) == second.amount_xof


def test_unknown_reference_and_get_ping(client, db):
    assert client.get("/paiement/notification/simulated/").status_code == 200
    assert client.post("/paiement/notification/simulated/", {"reference": "PAYNOPE"}).status_code == 404


def test_provider_down_during_notification_asks_for_a_retry(logged, order, monkeypatch):
    _start(logged, order)
    payment = _pending(order)

    def down(self, p):
        raise providers.ProviderError("injoignable")

    monkeypatch.setattr(providers.SimulatedProvider, "check", down)
    assert _notify(logged, payment).status_code == 503
    payment.refresh_from_db()
    assert payment.status == PS.PENDING


# --- CinetPay (appels réseau simulés) ----------------------------------------------


@pytest.fixture
def cinetpay(settings, monkeypatch):
    settings.PAYMENT_PROVIDER = "cinetpay"
    settings.CINETPAY_API_KEY = "cle-api"
    settings.CINETPAY_SITE_ID = "123456"
    settings.CINETPAY_SECRET_KEY = "secret-hmac"
    calls = []
    answers = {}

    def fake_post(self, path, payload):
        calls.append((path, payload))
        return answers[path](payload)

    monkeypatch.setattr(providers.CinetPayProvider, "_post", fake_post)
    return calls, answers


def _accepted(amount):
    def answer(payload):
        return {
            "code": "00",
            "message": "SUCCES",
            "data": {
                "amount": str(amount),
                "currency": "XOF",
                "status": "ACCEPTED",
                "payment_method": "OMBF",
            },
        }

    return answer


def test_cinetpay_initiation_redirects_to_its_payment_page(logged, order, cinetpay):
    calls, answers = cinetpay
    answers["/payment"] = lambda p: {
        "code": "201",
        "data": {"payment_url": "https://checkout.cinetpay.com/payment/abc", "payment_token": "tok"},
    }
    response = _start(logged, order)
    assert response.url == "https://checkout.cinetpay.com/payment/abc"
    path, payload = calls[0]
    assert payload["amount"] == 12_005 and payload["currency"] == "XOF"
    assert payload["notify_url"].endswith("/paiement/notification/cinetpay/")
    payment = _pending(order)
    assert payment.provider == "cinetpay"
    assert "cle-api" not in str(payment.raw_response)


def test_cinetpay_redirect_to_another_host_is_refused(logged, order, cinetpay):
    _, answers = cinetpay
    answers["/payment"] = lambda p: {"code": "201", "data": {"payment_url": "https://evil.example/pay"}}
    response = _start(logged, order)
    assert response.status_code == 302 and response.url.endswith(f"/compte/commandes/{order.number}/")
    assert order.payments.get().status == PS.FAILED


def _cinetpay_notification(client, payment, *, token=None):
    data = {"cpm_site_id": "123456", "cpm_trans_id": payment.reference, "cpm_amount": str(payment.amount_xof)}
    token = token if token is not None else providers.CinetPayProvider().expected_token(data)
    return client.post("/paiement/notification/cinetpay/", data, headers={"x-token": token})


def test_cinetpay_notification_with_bad_token_is_rejected(logged, order, cinetpay):
    _, answers = cinetpay
    answers["/payment"] = lambda p: {
        "code": "201",
        "data": {"payment_url": "https://checkout.cinetpay.com/x"},
    }
    _start(logged, order)
    payment = _pending(order)
    assert _cinetpay_notification(logged, payment, token="faux").status_code == 403
    payment.refresh_from_db()
    assert payment.status == PS.PENDING


def test_cinetpay_valid_notification_is_rechecked_with_the_api(logged, order, cinetpay):
    calls, answers = cinetpay
    answers["/payment"] = lambda p: {
        "code": "201",
        "data": {"payment_url": "https://checkout.cinetpay.com/x"},
    }
    _start(logged, order)
    payment = _pending(order)
    answers["/payment/check"] = _accepted(payment.amount_xof)
    assert _cinetpay_notification(logged, payment).status_code == 200
    assert calls[-1] == ("/payment/check", {"transaction_id": payment.reference})
    payment.refresh_from_db()
    order.refresh_from_db()
    assert payment.status == PS.SUCCEEDED and payment.operator == "orange"
    assert order.status == OS.DEPOSIT_PAID


def test_cinetpay_notification_alone_is_not_trusted(logged, order, cinetpay):
    """Notification authentique mais l'API dit « en attente » : rien n'est validé."""
    _, answers = cinetpay
    answers["/payment"] = lambda p: {
        "code": "201",
        "data": {"payment_url": "https://checkout.cinetpay.com/x"},
    }
    _start(logged, order)
    payment = _pending(order)
    answers["/payment/check"] = lambda p: {"code": "662", "data": {"status": "WAITING_FOR_CUSTOMER"}}
    _cinetpay_notification(logged, payment)
    order.refresh_from_db()
    assert order.status == OS.PENDING_DEPOSIT


# --- Droits d'accès --------------------------------------------------------------


def test_another_client_cannot_pay_or_see_the_payment(client, logged, order):
    _start(logged, order)
    payment = _pending(order)
    client.force_login(User.objects.create_user(phone="+22670900002"))
    assert _start(client, order).status_code == 404
    assert client.get(f"/paiement/{payment.reference}/").status_code == 404
    assert client.get(f"/paiement/simulation/{payment.reference}/").status_code == 404


def test_simulated_provider_is_unavailable_in_production(logged, order, settings):
    _start(logged, order)
    payment = _pending(order)
    settings.DEBUG = False
    settings.PAYMENT_ALLOW_SIMULATED = False
    with pytest.raises(ImproperlyConfigured):
        providers.get_provider("simulated")
    assert logged.get(f"/paiement/simulation/{payment.reference}/").status_code == 404
    assert _notify(logged, payment).status_code == 404


# --- Avoirs -------------------------------------------------------------------


def test_credit_covering_the_deposit_pays_it_directly(logged, order, shopper):
    Credit.objects.create(client=shopper, amount_xof=15_000, reason="Remboursement")
    response = _start(logged, order)
    order.refresh_from_db()
    assert response.status_code == 302 and order.status == OS.DEPOSIT_PAID
    assert not order.payments.exists()
    assert Credit.balance(shopper) == 15_000 - 12_001


def test_partial_credit_is_restored_when_the_payment_fails(logged, order, shopper):
    Credit.objects.create(client=shopper, amount_xof=2_000, reason="Remboursement")
    _start(logged, order)
    payment = _pending(order)
    assert payment.amount_xof == 10_005  # 12 001 − 2 000, arrondi à 5
    assert Credit.balance(shopper) == 0
    logged.post(f"/paiement/simulation/{payment.reference}/", {"decision": "refuse"})
    assert Credit.balance(shopper) == 2_000


# --- Réconciliation -----------------------------------------------------------------


def test_reconciliation_confirms_missed_notifications_and_expires_old_payments(logged, order, settings):
    _start(logged, order)
    paid = _pending(order)
    providers.SimulatedProvider.set_outcome(paid, providers.ACCEPTED)
    Payment.objects.filter(pk=paid.pk).update(created_at=timezone.now() - timedelta(minutes=5))

    other = Order.objects.create(
        client=order.client, contact_name="A", contact_phone="x", subtotal_xof=5, total_xof=5, deposit_xof=5
    )
    _start(logged, other)
    stale = _pending(other)
    Payment.objects.filter(pk=stale.pk).update(
        created_at=timezone.now() - timedelta(minutes=settings.PAYMENT_EXPIRY_MINUTES + 1)
    )

    stats = services.reconcile()
    paid.refresh_from_db()
    stale.refresh_from_db()
    assert paid.status == PS.SUCCEEDED and stale.status == PS.EXPIRED
    assert stats["expired"] == 1


# --- Remboursements -----------------------------------------------------------------


@pytest.fixture
def paid_order(logged, order):
    _start(logged, order)
    payment = _pending(order)
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED)
    _notify(logged, payment)
    order.refresh_from_db()
    return order


def test_refund_as_credit(paid_order, shopper):
    agent = User.objects.create_user(phone="+22670900003", role=User.Role.LOGISTICS, is_staff=True)
    amount = services.cancel_and_refund(
        paid_order, by=agent, mode="credit", reason="Rupture chez la fournisseuse"
    )
    paid_order.refresh_from_db()
    assert amount == 12_005
    assert paid_order.status == OS.CANCELLED
    assert Credit.balance(shopper) == 12_005
    assert paid_order.payments.get(kind="deposit").status == PS.REFUNDED
    assert AuditLog.objects.filter(action="refund").exists()


def test_manual_refund_requires_a_proof(paid_order):
    with pytest.raises(services.PaymentError, match="preuve"):
        services.cancel_and_refund(paid_order, by=None, mode="manual", reason="Rupture")
    services.cancel_and_refund(paid_order, by=None, mode="manual", reason="Rupture", proof="OM-REF-778899")
    refund = paid_order.payments.get(kind="refund")
    assert refund.amount_xof == 12_005 and refund.provider_reference == "OM-REF-778899"


def test_no_refund_after_purchase_in_china(paid_order):
    Order.objects.filter(pk=paid_order.pk).update(status=OS.PURCHASED)
    with pytest.raises(services.PaymentError, match="avant l'achat"):
        services.cancel_and_refund(paid_order, by=None, mode="credit", reason="Changement d'avis")


def test_rounding_to_5():
    assert [services.round_up_5(n) for n in (0, 1, 5, 6, 12_001)] == [0, 5, 5, 10, 12_005]


def test_csp_allows_the_payment_page_redirect(client, db):
    assert "form-action 'self' https://checkout.cinetpay.com" in client.get("/")["Content-Security-Policy"]


# --- Administration -----------------------------------------------------------------


@pytest.fixture
def team(client, db):
    from apps.comptes.tests.outils import login_team

    return login_team(client, User.objects.create_superuser(phone="+22670900009", password="pw-solide-123"))


def test_admin_cannot_mark_an_order_paid_by_hand(team, order):
    actions = team.get("/admin/orders/order/").context["action_form"].fields["action"].choices
    names = {name for name, _ in actions}
    assert "to_deposit_paid" not in names and "to_balance_paid" not in names
    team.post("/admin/orders/order/", {"action": "to_deposit_paid", "_selected_action": [order.pk]})
    order.refresh_from_db()
    assert order.status == OS.PENDING_DEPOSIT


def test_admin_cannot_simply_cancel_a_paid_order(paid_order, team):
    team.post("/admin/orders/order/", {"action": "to_cancelled", "_selected_action": [paid_order.pk]})
    paid_order.refresh_from_db()
    assert paid_order.status == OS.DEPOSIT_PAID


def test_admin_cancel_and_refund_as_credit(paid_order, shopper, team):
    data = {"action": "cancel_and_refund", "_selected_action": [paid_order.pk]}
    assert team.post("/admin/orders/order/", data).status_code == 200  # formulaire
    data.update({"apply": "1", "mode": "credit", "reason": "Rupture de stock", "proof": ""})
    assert team.post("/admin/orders/order/", data).status_code == 302
    paid_order.refresh_from_db()
    assert paid_order.status == OS.CANCELLED
    assert Credit.balance(shopper) == 12_005


def test_payments_and_credits_are_read_only_in_admin(paid_order, team):
    payment = paid_order.payments.get()
    assert team.get(f"/admin/payments/payment/{payment.pk}/change/").status_code == 200
    team.post(f"/admin/payments/payment/{payment.pk}/change/", {"amount_xof": 1})
    payment.refresh_from_db()
    assert payment.amount_xof == 12_005
    assert team.get("/admin/payments/payment/add/").status_code == 403


def test_order_page_offers_mobile_money_payment(logged, order):
    html = logged.get(f"/compte/commandes/{order.number}/").content.decode()
    assert f"/paiement/commande/{order.number}/" in html
    assert "Payer l&#x27;acompte par Mobile Money" in html or "Payer l'acompte par Mobile Money" in html
    assert "payer-simulation" not in html
