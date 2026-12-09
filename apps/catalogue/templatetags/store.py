import re
from functools import lru_cache
from pathlib import Path

from django import template
from django.contrib.staticfiles import finders
from django.templatetags.static import static
from django.utils.html import format_html
from django.utils.safestring import mark_safe

register = template.Library()

# Icône Lucide (static/icones/sprite.svg) selon un mot du slug de la catégorie.
# L'ordre compte : la première correspondance l'emporte.
CATEGORY_ICONS = {
    "telephone": "smartphone",
    "ecouteur": "headphones",
    "chargeur": "battery-charging",
    "mode": "shirt",
    "chaussure": "footprints",
    "cosmetique": "sparkles",
    "beaute": "sparkles",
    "electromenager": "plug",
    "cuisine": "cooking-pot",
    "moto": "motorbike",
    "sac": "handbag",
    "montre": "watch",
}
DEFAULT_CATEGORY_ICON = "package"

SPRITE = "icones/sprite.svg"


@lru_cache
def available_icons() -> frozenset:
    path = finders.find(SPRITE)
    return (
        frozenset(re.findall(r'<symbol id="([^"]+)"', Path(path).read_text("utf8"))) if path else frozenset()
    )


@register.simple_tag
def icon(name, css_class="", label=""):
    """Icône du sprite Lucide : {% icon "shopping-cart" %}, {% icon "check" "icon-sm" %}.

    Décorative par défaut (masquée aux lecteurs d'écran) ; avec label, elle est annoncée.
    """
    if name not in available_icons():
        raise template.TemplateSyntaxError(f"Icône inconnue « {name} » : l'ajouter à {SPRITE}.")
    classes = f"icon {css_class}".strip()
    a11y = format_html('role="img" aria-label="{}"', label) if label else mark_safe('aria-hidden="true"')  # nosec B308 (texte constant)
    return format_html('<svg class="{}" {}><use href="{}#{}"/></svg>', classes, a11y, static(SPRITE), name)


@register.filter
def fcfa(value):
    """12500 → « 12 500 » (séparateur des milliers à la française)."""
    if value in (None, ""):
        return "—"
    try:
        return f"{int(value):,}".replace(",", " ")
    except (TypeError, ValueError):
        return value


@register.filter
def num(value):
    """Decimal sans zéros inutiles, virgule décimale : 1.500 → « 1,5 »."""
    if value in (None, ""):
        return ""
    return format(value.normalize(), "f").replace(".", ",")


@register.filter
def pluriel(value, suffix="s"):
    """Pluriel à la française : 0 et 1 au singulier (« 0 produit »), « s » à partir de 2.

    Le filtre pluralize de Django écrirait « 0 produits ».
    """
    try:
        return suffix if abs(int(value)) >= 2 else ""
    except (TypeError, ValueError):
        return ""


@register.filter
def cat_icon(category):
    """Nom de l'icône de la catégorie, à passer à {% icon %}."""
    slug = getattr(category, "slug", "") or ""
    for key, name in CATEGORY_ICONS.items():
        if key in slug:
            return name
    return DEFAULT_CATEGORY_ICON


@register.simple_tag(takes_context=True)
def query_with(context, **kwargs):
    """Querystring actuelle avec des paramètres remplacés (tri, page…)."""
    params = context["request"].GET.copy()
    params.pop("page", None)
    for key, value in kwargs.items():
        if value in (None, ""):
            params.pop(key, None)
        else:
            params[key] = value
    return "?" + params.urlencode()
