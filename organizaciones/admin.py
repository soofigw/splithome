from django.contrib import admin

from paginas.indicadores import invalidar_total_casas

from .models import Invitacion, Membresia, Organizacion


class AdministracionSoloLectura(admin.ModelAdmin):
    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Organizacion)
class OrganizacionAdmin(AdministracionSoloLectura):
    list_display = ["nombre", "slug", "estado", "creada_en"]
    list_filter = ["estado", "creada_en"]
    search_fields = ["nombre", "slug"]
    actions = ["aprobar_organizaciones"]

    def has_aprobar_permission(self, request):
        return request.user.has_perm("organizaciones.aprobar_organizacion")

    @admin.action(permissions=["aprobar"], description="Aprobar organizaciones seleccionadas")
    def aprobar_organizaciones(self, request, queryset):
        cantidad = queryset.filter(estado=Organizacion.Estado.PENDIENTE).update(
            estado=Organizacion.Estado.APROBADA
        )
        if cantidad:
            invalidar_total_casas(queryset.db)
        self.message_user(request, f"Organizaciones aprobadas: {cantidad}.")


@admin.register(Membresia)
class MembresiaAdmin(AdministracionSoloLectura):
    list_display = ["usuario", "organizacion", "rol", "activa"]
    list_select_related = ["usuario", "organizacion"]
    list_filter = ["rol", "activa"]
    search_fields = ["usuario__email", "organizacion__nombre"]


@admin.register(Invitacion)
class InvitacionAdmin(AdministracionSoloLectura):
    list_display = ["correo", "organizacion", "rol", "vence_en", "aceptada_en"]
    list_select_related = ["organizacion"]
    list_filter = ["rol", "aceptada_en"]
    search_fields = ["correo", "organizacion__nombre"]
    exclude = ["hash_token"]
