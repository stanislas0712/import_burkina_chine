"""Vitrine : paliers de prix, filtres (prix, délai, revendeurs), recherche sans accents, affichage."""

from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template import Context, Template

from apps.catalogue.models import Category, Product, ProductImage, ProductPriceTier
from apps.catalogue.services import change_status
from apps.catalogue.storefront import (
    initial_total,
    lowest_price,
    price_steps,
    unit_price,
    with_price_range,
)

S = Product.Status


def _publish(product):
    ProductImage.objects.create(product=product, image=SimpleUploadedFile("a.jpg", b"x"))
    for status in (S.IN_REVIEW, S.PRICED, S.PUBLISHED):
        change_status(product, status)
    product.refresh_from_db()
    return product


def _make(supplier, category, name, cny, tiers=(), moq=1, days=None):
    product = Product.objects.create(
        supplier=supplier,
        name_original=name,
        name=name,
        price_cny=Decimal(cny),
        weight_kg=Decimal("0.5"),
        length_cm=20,
        width_cm=15,
        height_cm=10,
        stock=500,
        min_order_qty=moq,
        category=category,
    )
    for min_qty, rate in tiers:
        ProductPriceTier.objects.create(product=product, min_qty=min_qty, discount_rate=Decimal(rate))
    product = _publish(product)
    if days:
        Product.objects.filter(pk=product.pk).update(estimated_days_max=days)
        product.refresh_from_db()
    return product


# --- Paliers : même calcul côté serveur et côté navigateur ------------------------


@pytest.mark.django_db
def test_price_steps_follow_tiers(pricing_params, supplier, category):
    p = _make(supplier, category, "Écouteurs", 40, [(10, "0.08"), (50, "0.15")], moq=2)
    steps = price_steps(p)
    assert [qty for qty, _ in steps] == [2, 10, 50]
    for qty, unit in steps:
        assert unit == unit_price(p, qty)
    units = [unit for _, unit in steps]
    assert units == sorted(units, reverse=True)
    # Juste sous un seuil : prix du palier précédent.
    assert unit_price(p, 9) == steps[0][1]
    assert unit_price(p, 49) == steps[1][1]


@pytest.mark.django_db
def test_initial_total_is_moq_tier_price_times_moq(pricing_params, supplier, category):
    # MOQ 10 = premier palier : le total initial doit déjà appliquer la remise.
    p = _make(supplier, category, "Coque", 20, [(10, "0.10")], moq=10)
    assert initial_total(p) == unit_price(p, 10) * 10
    assert initial_total(p) < p.price_xof * 10


@pytest.mark.django_db
def test_product_page_shows_server_computed_total(client, pricing_params, supplier, category):
    p = _make(supplier, category, "Coque", 20, [(10, "0.10")], moq=10)
    html = client.get(f"/p/{p.slug}/").content.decode()
    total = f"{initial_total(p):,}".replace(",", " ")
    assert total in html or f"{initial_total(p):,}".replace(",", " ") in html
    assert '<div class="tier active" data-min="10">' in html


# --- Filtre de prix : chevauchement avec la fourchette affichée ---------------------


@pytest.mark.django_db
def test_price_range_annotation_matches_python(pricing_params, supplier, category):
    _make(supplier, category, "A", 20, [(10, "0.10"), (100, "0.30")])
    _make(supplier, category, "B", 35)
    for p in with_price_range(Product.objects.prefetch_related("price_tiers")):
        assert p.from_price == lowest_price(p)


@pytest.mark.django_db
def test_price_filter_keeps_products_whose_range_overlaps(client, pricing_params, supplier, category):
    p = _make(supplier, category, "Coque dégressive", 20, [(10, "0.10")])
    low, high = lowest_price(p), p.price_xof
    assert low < high
    # Un plafond entre le prix « à partir de » et le prix de base garde le produit.
    response = client.get("/produits/", {"prix_max": low})
    assert p in response.context["page"].object_list
    response = client.get("/produits/", {"prix_min": high})
    assert p in response.context["page"].object_list
    response = client.get("/produits/", {"prix_max": low - 1})
    assert p not in response.context["page"].object_list


# --- Recherche insensible aux accents ------------------------------------------


@pytest.mark.django_db
def test_search_ignores_accents(client, pricing_params, supplier, category):
    p = _make(supplier, category, "Écouteurs sans fil", 20)
    for q in ("ecouteurs", "ÉCOUTEURS", "Ecouteur"):
        response = client.get("/produits/", {"q": q})
        assert p in response.context["page"].object_list, q


# --- Délai : règle « au plus N jours », options utiles uniquement ----------------


@pytest.mark.django_db
def test_delay_options_only_split_the_results(client, pricing_params, supplier, category):
    fast = _make(supplier, category, "Rapide", 20, days=20)
    _make(supplier, category, "Lent", 20, days=40)
    response = client.get("/produits/")
    options = {o["days"]: o["count"] for o in response.context["delay_options"]}
    # 15 j : aucun produit, 45 j et plus : tous → options inutiles, masquées.
    assert options == {20: 1, 30: 1}
    response = client.get("/produits/", {"delai": 20})
    assert list(response.context["page"].object_list) == [fast]
    assert "Arrivée en 20 jours au plus" in response.content.decode()


# --- Revendeurs : badge et filtre suivent la même règle --------------------------


@pytest.mark.django_db
def test_reseller_filter_and_badge_agree(client, pricing_params, supplier, category):
    bulk = _make(supplier, category, "Gros volume", 20, [(10, "0.08")])
    small = _make(supplier, category, "Petit palier", 20, [(3, "0.05")])
    response = client.get("/produits/", {"revendeur": 1})
    assert list(response.context["page"].object_list) == [bulk]
    html = client.get("/produits/").content.decode()
    assert html.count('<span class="tag">Prix dégressif</span>') == 1
    assert small.name in html


# --- Affichage : icônes, pluriel ---------------------------------------------------


@pytest.mark.django_db
def test_sidebar_shows_category_icons(client, pricing_params, supplier, category):
    sub = Category.objects.create(
        name="Écouteurs et audio", slug="accessoires-telephone-ecouteurs", parent=category
    )
    _make(supplier, sub, "Casque", 20)
    html = client.get("/produits/").content.decode()
    assert '<use href="/static/icones/sprite.svg#smartphone"/>' in html


@pytest.mark.parametrize(("n", "expected"), [(0, "0 produit"), (1, "1 produit"), (2, "2 produits")])
def test_french_plural(n, expected):
    out = Template("{% load store %}{{ n }} produit{{ n|pluriel }}").render(Context({"n": n}))
    assert out == expected


@pytest.mark.django_db
def test_empty_search_says_zero_produit(client, pricing_params):
    html = client.get("/produits/", {"q": "introuvable"}).content.decode()
    assert "0 produits" not in html
