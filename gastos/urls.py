from django.urls import path

from . import views

app_name = "gastos"

urlpatterns = [
    path("gastos/", views.VistaGastos.as_view(), name="lista"),
    path("gastos/nuevo/", views.VistaFormularioGasto.as_view(), name="nuevo"),
    path("gastos/<uuid:pk>/", views.VistaDetalleGasto.as_view(), name="detalle"),
    path("gastos/<uuid:pk>/editar/", views.VistaFormularioGasto.as_view(), name="editar"),
    path("gastos/<uuid:pk>/estado/<slug:accion>/", views.VistaEstadoGasto.as_view(), name="estado"),
    path("gastos/<uuid:pk>/ticket/", views.VistaTicket.as_view(), name="ticket"),
    path("gastos/<uuid:pk>/miniatura/", views.VistaTicket.as_view(miniatura=True), name="miniatura"),
    path("categorias/", views.VistaCategorias.as_view(), name="categorias"),
    path("categorias/nueva/", views.VistaFormularioCategoria.as_view(), name="categoria_nueva"),
    path("categorias/<uuid:pk>/editar/", views.VistaFormularioCategoria.as_view(), name="categoria_editar"),
    path("saldos/", views.VistaSaldos.as_view(), name="saldos"),
    path("liquidaciones/", views.VistaLiquidaciones.as_view(), name="liquidaciones"),
    path("salir/", views.VistaSalir.as_view(), name="salir"),
]
