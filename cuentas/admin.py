from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin

from organizaciones.permisos import administra_plataforma

from .forms import FormularioCambioUsuario, FormularioCreacionUsuario

UsuarioPersonalizado = get_user_model()


@admin.register(UsuarioPersonalizado)
class UsuarioPersonalizadoAdmin(UserAdmin):
    add_form = FormularioCreacionUsuario
    form = FormularioCambioUsuario
    model = UsuarioPersonalizado
    list_display = ["email", "username", "is_superuser"]

    def get_readonly_fields(self, request, obj=None):
        base = super().get_readonly_fields(request, obj)
        if obj is None:
            return base
        campos = ("is_active",)
        if not request.user.is_superuser or administra_plataforma(obj):
            campos += ("is_staff", "is_superuser", "groups", "user_permissions")
        return (*base, *campos)

    def has_delete_permission(self, request, obj=None):
        return (obj is None or not administra_plataforma(obj)) and super().has_delete_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        if obj and administra_plataforma(obj) and not request.user.is_superuser:
            return False
        return super().has_change_permission(request, obj)
