from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404

from .models import Membresia, Organizacion


class OrganizacionMixin:
    requiere_administrador = False
    solo_casa_activa = False

    def dispatch(self, request, *args, **kwargs):
        self.membresia = get_object_or_404(
            Membresia.objects.select_related("organizacion"),
            usuario=request.user, activa=True, organizacion__slug=kwargs["slug"],
        )
        self.organizacion = self.membresia.organizacion
        estado = self.organizacion.estado
        if estado not in (Organizacion.Estado.APROBADA, Organizacion.Estado.ARCHIVADA):
            raise Http404
        self.casa_archivada = estado == Organizacion.Estado.ARCHIVADA
        if self.casa_archivada and (self.solo_casa_activa or request.method not in {"GET", "HEAD", "OPTIONS"}):
            raise PermissionDenied("La casa está archivada y es de solo lectura.")
        if self.requiere_administrador and self.membresia.rol != Membresia.Rol.ADMINISTRADOR:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def objeto_de_organizacion(self, queryset, **filtros):
        return get_object_or_404(queryset, organizacion=self.organizacion, **filtros)

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            organizacion=self.organizacion, membresia_actual=self.membresia,
            casa_archivada=self.casa_archivada, **kwargs,
        )
