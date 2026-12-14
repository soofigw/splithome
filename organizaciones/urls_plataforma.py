from django.urls import path

from . import panel

app_name = "plataforma"

urlpatterns = [
    path("", panel.VistaPlataforma.as_view(), name="inicio"),
    path("casas/", panel.VistaCasasGlobal.as_view(), name="casas"),
    path("casas/<uuid:pk>/", panel.VistaCasaGlobal.as_view(), name="casa"),
    path("casas/<uuid:pk>/accion/<slug:accion>/", panel.AccionCasaGlobal.as_view(), name="accion_casa"),
    path("casas/<uuid:pk>/cierres/<uuid:solicitud_id>/<slug:accion>/",
         panel.AccionCasaGlobal.as_view(), name="resolver_cierre"),
    path("cierres/", panel.VistaCierresGlobal.as_view(), name="cierres"),
    path("usuarios/", panel.VistaUsuariosGlobal.as_view(), name="usuarios"),
    path("usuarios/<int:pk>/<slug:accion>/", panel.AccionCuentaGlobal.as_view(), name="accion_cuenta"),
]
