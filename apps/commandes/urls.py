from django.urls import path

from . import views

app_name = "orders"

urlpatterns = [
    path("panier/", views.cart_view, name="cart"),
    path("panier/ajouter/", views.cart_add, name="cart_add"),
    path("panier/<str:key>/", views.cart_update, name="cart_update"),
    path("commande/", views.checkout, name="checkout"),
    path("compte/commandes/", views.order_list, name="list"),
    path("compte/commandes/<str:number>/", views.order_detail, name="detail"),
]
