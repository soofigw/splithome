from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404

from .models import Membresia, Organizacion


class OrganizacionMixin:
    requiere_administrador = False

    def dispatch(self, request, *args, **kwargs):
        self.membresia = get_object_or_404(
            Membresia.objects.select_related("organizacion"),
            usuario=request.user, activa=True, organizacion__slug=kwargs["slug"],
            organizacion__estado=Organizacion.Estado.APROBADA,
        )
        self.organizacion = self.membresia.organizacion
        if self.requiere_administrador and self.membresia.rol != Membresia.Rol.ADMINISTRADOR:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def objeto_de_organizacion(self, queryset, **filtros):
        return get_object_or_404(queryset, organizacion=self.organizacion, **filtros)

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            organizacion=self.organizacion, membresia_actual=self.membresia, **kwargs
        )
