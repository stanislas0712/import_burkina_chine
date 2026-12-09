from django.urls import path

from . import views

app_name = "accounts"

urlpatterns = [
    path("connexion/", views.login_phone, name="login"),
    path("connexion/code/", views.login_code, name="login_code"),
    path("deconnexion/", views.logout_view, name="logout"),
    path("compte/sms/", views.sms_preferences, name="sms_preferences"),
]
