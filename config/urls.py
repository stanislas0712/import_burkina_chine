from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path

from apps.backoffice.tableau_de_bord import dashboard


def healthcheck(request):
    """Utilisé par Docker/Nginx pour vérifier que l'application répond."""
    return JsonResponse({"status": "ok"})


admin.site.site_header = "Import Chine – Burkina · Back-office"
admin.site.site_title = "Back-office"

urlpatterns = [
    # Double authentification de l'équipe, déclarée avant l'admin pour ne pas être capturée par lui.
    path(f"{settings.ADMIN_URL}securite/", include("apps.comptes.urls_deux_facteurs")),
    path(f"{settings.ADMIN_URL}tableau-de-bord/", admin.site.admin_view(dashboard), name="tableau_de_bord"),
    path(settings.ADMIN_URL, admin.site.urls),
    path("health/", healthcheck, name="healthcheck"),
    path("fournisseuse/", include("apps.fournisseuse.urls")),
    path("paiement/", include("apps.paiements.urls")),
    path("", include("apps.comptes.urls")),
    path("", include("apps.commandes.urls")),
    path("", include("apps.catalogue.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
