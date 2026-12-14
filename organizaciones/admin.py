from django.contrib import admin
from django.core.exceptions import ValidationError

from .gestion import moderar_casa
from .models import AccionAdministrativa, Invitacion, Membresia, Organizacion, SolicitudCierre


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
        cantidad = 0
        for casa_id in queryset.filter(estado=Organizacion.Estado.PENDIENTE).values_list("pk", flat=True):
            try:
                moderar_casa(request.user, casa_id, "aprobar", "Aprobación desde Django Admin.")
            except ValidationError as error:
                self.message_user(request, error.messages[0], level="warning")
            else:
                cantidad += 1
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


@admin.register(SolicitudCierre, AccionAdministrativa)
class AuditoriaAdmin(AdministracionSoloLectura):
    search_fields = ["casa_nombre", "casa_id_original"]
