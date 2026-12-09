"""Règles d'argent et d'affichage de la boutique : remises, acompte, aperçu de partage."""

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.catalogue.models import Product, ProductImage, ProductPriceTier, ProductVariant
from apps.catalogue.pricing import goods_cost_xof
from apps.catalogue.services import change_status
from apps.catalogue.storefront import max_discount, unit_price
from apps.commandes import services as order_services
from apps.commandes.cart import CartLine

S = Product.Status


def _publish(product):
    ProductImage.objects.create(product=product, image=SimpleUploadedFile("a.jpg", b"x"))
    for status in (S.IN_REVIEW, S.PRICED, S.PUBLISHED):
        change_status(product, status)
    product.refresh_from_db()
    return product


# --- Remises revendeurs : jamais sous le coût de revient --------------------------


@pytest.mark.django_db
def test_max_discount_follows_margin(pricing_params, product):
    change_status(product, S.IN_REVIEW)
    change_status(product, S.PRICED)
    # m = 25 % → remise max = 0,25 / 1,25 = 20 %
    assert max_discount(product) == Decimal("0.2")


@pytest.mark.django_db
def test_admin_refuses_a_discount_that_sells_at_a_loss(pricing_params, product):
    change_status(product, S.IN_REVIEW)
    change_status(product, S.PRICED)
    tier = ProductPriceTier(product=product, min_qty=10, discount_rate=Decimal("0.5"))
    with pytest.raises(ValidationError, match="Remise maximale"):
        tier.full_clean()
    ProductPriceTier(product=product, min_qty=10, discount_rate=Decimal("0.15")).full_clean()


@pytest.mark.django_db
def test_existing_excessive_discount_is_capped_at_cost(pricing_params, product):
    """Une remise devenue trop forte (marge baissée depuis) ne fait jamais vendre à perte."""
    _publish(product)
    ProductPriceTier.objects.create(product=product, min_qty=10, discount_rate=Decimal("0.5"))
    assert unit_price(product, 10) >= product.estimated_cost_xof
    assert unit_price(product, 10) < product.price_xof


# --- Acompte : couvre le prix d'achat, variantes comprises -----------------------


@pytest.mark.django_db
def test_deposit_covers_purchase_cost_of_expensive_variant(pricing_params, product, monkeypatch):
    variant = ProductVariant.objects.create(product=product, label_original="Pro", price_cny=Decimal("300"))
    _publish(product)
    variant.refresh_from_db()
    monkeypatch.setattr(order_services, "deposit_rate", lambda: Decimal("0.1"))

    line = CartLine(key="k", product=product, variant=variant, quantity=2)
    deposit = order_services.compute_deposit([line], line.line_total_xof)

    # 300 × 1,05 × 85 × 1,02 = 27 310,50 FCFA par unité, pour 2 unités
    assert goods_cost_xof(product, variant) == Decimal("27310.5")
    assert deposit >= 2 * 27_311


@pytest.mark.django_db
def test_goods_cost_of_product_without_variant(pricing_params, product):
    _publish(product)
    assert goods_cost_xof(product) == Decimal("9103.5")


# --- Aperçu WhatsApp / Facebook : og:image toujours une URL valide ----------------


@pytest.mark.django_db
def test_og_image_with_local_storage(client, pricing_params, product):
    _publish(product)
    html = client.get(f"/p/{product.slug}/").content.decode()
    assert 'property="og:image" content="http://testserver/media/products/' in html


@pytest.mark.django_db
def test_og_image_with_s3_storage_is_not_prefixed_twice(client, settings, pricing_params, product):
    settings.MEDIA_URL = "https://cdn.example.com/media/"  # URL complète, comme S3
    _publish(product)
    html = client.get(f"/p/{product.slug}/").content.decode()
    assert 'property="og:image" content="https://cdn.example.com/media/products/' in html
    assert "testserverhttps" not in html


# --- Arrondi : celui du back-office, pas une valeur fixe -------------------------


@pytest.mark.django_db
def test_tier_prices_use_back_office_rounding(client, pricing_params, product):
    from apps.backoffice.models import PricingSettings

    PricingSettings.objects.filter().update(rounding_step_xof=500)
    _publish(product)
    ProductPriceTier.objects.create(product=product, min_qty=10, discount_rate=Decimal("0.07"))
    assert product.price_xof % 500 == 0
    assert unit_price(product, 10) % 500 == 0

    html = client.get(f"/p/{product.slug}/").content.decode()
    # Le navigateur reçoit les prix déjà arrondis par le serveur.
    assert f"[10, {unit_price(product, 10)}]" in html
