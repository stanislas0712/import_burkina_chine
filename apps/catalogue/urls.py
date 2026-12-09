from django.urls import path
from django.views.generic import TemplateView

from . import views

app_name = "catalog"

urlpatterns = [
    path("", views.home, name="home"),
    path("produits/", views.product_list, name="search"),
    path("c/<slug:slug>/", views.product_list, name="category"),
    path("p/<slug:slug>/", views.product_detail, name="product"),
    path("nos-prix/", TemplateView.as_view(template_name="catalogue/nos_prix.html"), name="pricing"),
]
