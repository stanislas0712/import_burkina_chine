from decimal import Decimal

import pytest
from django.core.files.base import ContentFile

from apps.backoffice.models import ExchangeRate, FreightMode, FreightRate, PricingSettings
from apps.catalogue.models import Category, Product, ProductImage, ProductPriceTier
from apps.catalogue.services import change_status
from apps.catalogue.storefront import tier_table, unit_price
from apps.commandes.models import Order
from apps.comptes.models import PhoneOTP, User
from apps.comptes.otp import OTPError, normalize_phone, request_otp, verify_otp


@pytest.fixture
def product(db, settings):
    settings.DEBUG = True
    PricingSettings.objects.create(
        supplier_commission=Decimal("0.05"),
        transfer_fee=Decimal("0.03"),
        customs_rate=Decimal("0.2"),
        margin_rate=Decimal("0.25"),
        deposit_rate=Decimal("0.5"),
    )
    ExchangeRate.objects.create(cny_to_xof=Decimal("84.5"))
    FreightRate.objects.create(
        mode=FreightMode.AIR, price_per_kg_xof=7500, transit_days_min=10, transit_days_max=18
    )
    supplier = User.objects.create_user(phone="+8613800000001", role=User.Role.SUPPLIER)
    cat = Category.objects.create(name="Écouteurs", slug="ecouteurs")
    p = Product.objects.create(
        supplier=supplier,
        name_original="Earbuds",
        name="Écouteurs",
        price_cny=Decimal("28"),
        weight_kg=Decimal("0.12"),
        min_order_qty=2,
        stock=100,
        category=cat,
    )
    img = ProductImage(product=p)
    img.image.save("x.webp", ContentFile(b"fake"), save=False)
    img.save()
    ProductPriceTier.objects.create(product=p, min_qty=10, discount_rate=Decimal("0.10"))
    for s in (Product.Status.IN_REVIEW, Product.Status.PRICED, Product.Status.PUBLISHED):
        change_status(p, s)
    p.refresh_from_db()
    return p


def test_tier_prices(product):
    assert unit_price(product, 2) == product.price_xof
    discounted = unit_price(product, 10)
    assert discounted < product.price_xof and discounted % 50 == 0
    rows = tier_table(product)
    assert [(r["min"], r["max"]) for r in rows] == [(2, 9), (10, None)]


def test_pages_render(client, product):
    assert client.get("/").status_code == 200
    assert client.get("/produits/?q=écouteurs").context["page"].paginator.count == 1
    assert client.get(f"/p/{product.slug}/").status_code == 200
    assert client.get("/c/ecouteurs/").status_code == 200


def test_unpublished_product_is_hidden(client, product):
    change_status(product, Product.Status.SUSPENDED)
    assert client.get(f"/p/{product.slug}/").status_code == 404


def test_checkout_creates_order_with_deposit(client, product):
    user = User.objects.create_user(phone="+22670000010")
    client.force_login(user)
    client.post("/panier/ajouter/", {"product": product.pk, "quantity": 10})
    response = client.post(
        "/commande/", {"delivery_method": "pickup", "contact_name": "Awa", "contact_phone": "+22670000010"}
    )
    order = Order.objects.get(client=user)
    assert response.status_code == 302
    assert order.total_xof == unit_price(product, 10) * 10
    assert order.deposit_xof >= order.total_xof // 2
    assert order.items.get().quantity == 10
    assert client.session.get("cart") == {}


def test_order_below_minimum_is_refused(client, product):
    user = User.objects.create_user(phone="+22670000011")
    client.force_login(user)
    client.post("/panier/ajouter/", {"product": product.pk, "quantity": 1})
    client.post(
        "/commande/", {"delivery_method": "pickup", "contact_name": "A", "contact_phone": "70 00 00 11"}
    )
    assert not Order.objects.exists()


def test_client_cannot_see_someone_elses_order(client, product):
    owner = User.objects.create_user(phone="+22670000012")
    client.force_login(owner)
    client.post("/panier/ajouter/", {"product": product.pk, "quantity": 2})
    client.post(
        "/commande/", {"delivery_method": "pickup", "contact_name": "A", "contact_phone": "70 00 00 11"}
    )
    order = Order.objects.get()
    client.force_login(User.objects.create_user(phone="+22670000013"))
    assert client.get(f"/compte/commandes/{order.number}/").status_code == 404


def test_simulated_payment_disabled_in_production(client, product, settings):
    user = User.objects.create_user(phone="+22670000014")
    client.force_login(user)
    client.post("/panier/ajouter/", {"product": product.pk, "quantity": 2})
    client.post(
        "/commande/", {"delivery_method": "pickup", "contact_name": "A", "contact_phone": "70 00 00 11"}
    )
    order = Order.objects.get()
    settings.DEBUG = False
    assert client.post(f"/compte/commandes/{order.number}/payer-simulation/").status_code == 404
    order.refresh_from_db()
    assert order.status == Order.Status.PENDING_DEPOSIT


@pytest.mark.django_db
def test_otp_flow_and_limits():
    phone = normalize_phone("70 12 34 56")
    assert phone == "+22670123456"
    code = request_otp(phone)
    assert not verify_otp(phone, "000000" if code != "000000" else "111111")
    assert verify_otp(phone, code)
    with pytest.raises(OTPError):
        verify_otp(phone, code)  # usage unique
    request_otp(phone)
    request_otp(phone)
    with pytest.raises(OTPError):
        request_otp(phone)  # 4e envoi refusé
    assert PhoneOTP.objects.filter(phone=phone).count() == 3


@pytest.mark.django_db
def test_otp_login_creates_client(client, settings):
    settings.DEBUG = True
    client.post("/connexion/", {"phone": "70999999"})
    otp_code = client.get("/connexion/code/").context["messages"]
    code = next(str(m) for m in otp_code).split()[-1].rstrip(".")
    response = client.post("/connexion/code/", {"code": code})
    assert response.status_code == 302
    assert User.objects.get(phone="+22670999999").role == User.Role.CLIENT


def test_checkout_refuses_a_fake_recipient_phone(client, product):
    user = User.objects.create_user(phone="+22670000015")
    client.force_login(user)
    client.post("/panier/ajouter/", {"product": product.pk, "quantity": 10})
    response = client.post(
        "/commande/", {"delivery_method": "pickup", "contact_name": "A", "contact_phone": "12"}
    )
    assert response.status_code == 200
    assert "Téléphone du destinataire" in response.content.decode()
    assert not Order.objects.exists()


@pytest.mark.django_db
def test_pricing_page_explains_what_the_price_includes(client):
    html = client.get("/nos-prix/").content.decode()
    for item in ["Achat en Chine", "Transport Chine", "Douane et taxes", "Transitaire", "Où va votre argent"]:
        assert item in html
