from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied


PERMISO_PLATAFORMA = "organizaciones.aprobar_organizacion"
GRUPO_PLATAFORMA = "Administradores de plataforma"


def administra_plataforma(usuario):
    return usuario.is_active and usuario.is_staff and usuario.has_perm(PERMISO_PLATAFORMA)


def exigir_plataforma(usuario):
    if not administra_plataforma(usuario):
        raise PermissionDenied


def bloquear_plataforma():
    Permission.objects.select_for_update(of=("self",)).get(
        content_type__app_label="organizaciones", content_type__model="organizacion",
        codename="aprobar_organizacion",
    )


class PlataformaMixin(LoginRequiredMixin):
    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            exigir_plataforma(request.user)
        return super().dispatch(request, *args, **kwargs)
