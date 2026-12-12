from django.contrib import admin

from organizaciones.admin import AdministracionSoloLectura

from .models import Categoria, CambioEstadoGasto, EventoStripe, Gasto, Liquidacion, Reparto


class InlineSoloLectura(admin.TabularInline):
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class RepartoInline(InlineSoloLectura):
    model = Reparto

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            "participante__usuario", "participante__organizacion"
        )


class HistorialInline(InlineSoloLectura):
    model = CambioEstadoGasto

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("actor__usuario", "actor__organizacion")


@admin.register(Gasto)
class GastoAdmin(AdministracionSoloLectura):
    list_display = ["descripcion", "organizacion", "categoria", "fecha", "estado", "importe_centavos"]
    list_filter = ["estado", "modalidad", "fecha"]
    list_select_related = ["organizacion", "categoria"]
    search_fields = ["descripcion", "organizacion__nombre", "pagador__usuario__email"]
    inlines = [RepartoInline, HistorialInline]
    exclude = ["ticket", "miniatura", "participantes"]


@admin.register(Categoria)
class CategoriaAdmin(AdministracionSoloLectura):
    list_display = ["nombre", "organizacion", "activa"]
    list_select_related = ["organizacion"]
    list_filter = ["activa"]
    search_fields = ["nombre", "organizacion__nombre"]


@admin.register(Reparto)
class RepartoAdmin(AdministracionSoloLectura):
    list_display = ["gasto", "participante", "importe_centavos"]
    list_select_related = ["gasto", "participante__usuario", "participante__organizacion"]
    list_filter = ["gasto__modalidad"]
    search_fields = ["gasto__descripcion", "participante__usuario__email"]


@admin.register(CambioEstadoGasto)
class CambioEstadoAdmin(AdministracionSoloLectura):
    list_display = ["gasto", "actor", "anterior", "nuevo", "fecha"]
    list_select_related = ["gasto", "actor__usuario", "actor__organizacion"]
    list_filter = ["nuevo", "fecha"]
    search_fields = ["gasto__descripcion", "actor__usuario__email", "comentario"]


@admin.register(Liquidacion)
class LiquidacionAdmin(AdministracionSoloLectura):
    list_display = ["organizacion", "deudor", "acreedor", "importe_centavos", "metodo", "estado"]
    list_select_related = [
        "organizacion", "deudor__usuario", "deudor__organizacion",
        "acreedor__usuario", "acreedor__organizacion",
    ]
    list_filter = ["estado", "metodo"]
    search_fields = ["organizacion__nombre", "deudor__usuario__email", "acreedor__usuario__email"]


@admin.register(EventoStripe)
class EventoStripeAdmin(AdministracionSoloLectura):
    list_display = ["identificador", "tipo", "registrado_en"]
    list_filter = ["tipo", "registrado_en"]
    search_fields = ["identificador", "tipo", "liquidacion__sesion_stripe"]
