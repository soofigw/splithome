from django.urls import path

from .views import VistaPerfil


app_name = "cuentas"

urlpatterns = [
    path("perfil/", VistaPerfil.as_view(), name="perfil"),
]
