from django.urls import path

from . import views
from .panel import VistaConfiguracion

app_name = "organizaciones"

urlpatterns = [
    path("casas/", views.VistaOrganizaciones.as_view(), name="lista"),
    path("casas/nueva/", views.VistaRegistrarOrganizacion.as_view(), name="registrar"),
    path("invitaciones/<str:token>/", views.VistaAceptarInvitacion.as_view(), name="aceptar"),
    path("o/<slug:slug>/", views.VistaOrganizacion.as_view(), name="detalle"),
    path("o/<slug:slug>/integrantes/", views.VistaIntegrantes.as_view(), name="integrantes"),
    path("o/<slug:slug>/invitar/", views.VistaInvitar.as_view(), name="invitar"),
    path("o/<slug:slug>/configuracion/", VistaConfiguracion.as_view(), name="configuracion"),
]
