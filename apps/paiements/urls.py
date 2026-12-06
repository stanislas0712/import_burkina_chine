from django.urls import path

from . import views

app_name = "payments"

urlpatterns = [
    path("commande/<str:number>/", views.start, name="start"),
    path("notification/<slug:provider>/", views.notify, name="notify"),
    path("simulation/<str:reference>/", views.simulated, name="simulated"),
    path("<str:reference>/", views.status, name="status"),
]
