from django.urls import path

from . import views

app_name = "gastos"

urlpatterns = [
    path("gastos/", views.VistaGastos.as_view(), name="lista"),
    path("gastos/exportar/", views.VistaExportarGastos.as_view(), name="exportar"),
    path("gastos/nuevo/", views.VistaFormularioGasto.as_view(), name="nuevo"),
    path("gastos/<uuid:pk>/", views.VistaDetalleGasto.as_view(), name="detalle"),
    path("gastos/<uuid:pk>/editar/", views.VistaFormularioGasto.as_view(), name="editar"),
    path("gastos/<uuid:pk>/estado/<slug:accion>/", views.VistaEstadoGasto.as_view(), name="estado"),
    path("gastos/<uuid:pk>/ticket/", views.VistaTicket.as_view(), name="ticket"),
    path("gastos/<uuid:pk>/miniatura/", views.VistaTicket.as_view(miniatura=True), name="miniatura"),
    path("categorias/", views.VistaCategorias.as_view(), name="categorias"),
    path("categorias/nueva/", views.VistaFormularioCategoria.as_view(), name="categoria_nueva"),
    path("categorias/<uuid:pk>/editar/", views.VistaFormularioCategoria.as_view(), name="categoria_editar"),
    path("categorias/<uuid:pk>/eliminar/", views.VistaEliminarCategoria.as_view(), name="categoria_eliminar"),
    path("saldos/", views.VistaSaldos.as_view(), name="saldos"),
    path("liquidaciones/", views.VistaLiquidaciones.as_view(), name="liquidaciones"),
    path("liquidaciones/iniciar/", views.VistaIniciarPago.as_view(), name="iniciar_pago"),
    path("liquidaciones/<uuid:pk>/continuar/", views.VistaContinuarPago.as_view(), name="continuar_pago"),
    path("liquidaciones/<uuid:pk>/checkout/<slug:accion>/", views.VistaCerrarCheckout.as_view(), name="cerrar_checkout"),
    path("liquidaciones/<uuid:pk>/retorno/", views.VistaRetornoPago.as_view(), name="retorno_pago"),
    path("liquidaciones/<uuid:pk>/ajuste/<slug:accion>/", views.VistaResolverAjuste.as_view(), name="resolver_ajuste"),
    path("salir/", views.VistaSalir.as_view(), name="salir"),
]
