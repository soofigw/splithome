from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View
from django.views.generic import ListView, TemplateView

from .gestion import (
    TRANSICIONES, cancelar_cierre, configurar_casa, gestionar_cuenta, moderar_casa,
    permite_eliminar, resolver_cierre, solicitar_cierre, transferir_casa,
)
from .mixins import OrganizacionMixin
from .models import AccionAdministrativa, Membresia, Organizacion, SolicitudCierre
from .permisos import PlataformaMixin


class Motivo(forms.Form):
    motivo = forms.CharField(max_length=500, widget=forms.Textarea(attrs={"rows": 3}))
    confirmacion = forms.CharField(max_length=100, required=False)


class DatosCasa(forms.ModelForm):
    class Meta:
        model = Organizacion
        fields = ["nombre", "descripcion"]
        widgets = {"descripcion": forms.Textarea(attrs={"rows": 3})}
        labels = {"descripcion": "Descripción"}


class VistaPlataforma(PlataformaMixin, TemplateView):
    template_name = "plataforma/inicio.html"

    def get_context_data(self, **kwargs):
        totales = Organizacion.objects.aggregate(**{
            estado.name.lower(): Count("pk", filter=Q(estado=estado)) for estado in Organizacion.Estado
        })
        return super().get_context_data(
            totales=totales, usuarios=get_user_model().objects.count(),
            cierres=SolicitudCierre.objects.filter(estado=SolicitudCierre.Estado.PENDIENTE).count(),
            pendientes=Organizacion.objects.filter(estado=Organizacion.Estado.PENDIENTE)[:5],
            actividad=AccionAdministrativa.objects.select_related("actor", "cuenta")[:8],
            **kwargs,
        )


class ListaPlataforma(PlataformaMixin, ListView):
    paginate_by = 20

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            busqueda=self.request.GET.get("q", "").strip()[:100],
            filtro_estado=self.request.GET.get("estado", ""),
            **kwargs,
        )


class VistaCasasGlobal(ListaPlataforma):
    template_name = "plataforma/casas.html"
    context_object_name = "casas"

    def get_queryset(self):
        casas = Organizacion.objects.annotate(integrantes=Count("membresias", filter=Q(membresias__activa=True)))
        estado = self.request.GET.get("estado")
        busqueda = self.request.GET.get("q", "").strip()[:100]
        if estado in Organizacion.Estado.values:
            casas = casas.filter(estado=estado)
        if busqueda:
            casas = casas.filter(Q(nombre__icontains=busqueda) | Q(slug__icontains=busqueda))
        return casas.order_by("nombre", "pk")

    def get_context_data(self, **kwargs):
        return super().get_context_data(estados=Organizacion.Estado.choices, **kwargs)


class VistaUsuariosGlobal(ListaPlataforma):
    template_name = "plataforma/usuarios.html"
    context_object_name = "cuentas"

    def get_queryset(self):
        cuentas = get_user_model().objects.order_by("email", "pk")
        estado = self.request.GET.get("estado")
        busqueda = self.request.GET.get("q", "").strip()[:100]
        if estado in ("activa", "inactiva"):
            cuentas = cuentas.filter(is_active=estado == "activa")
        if busqueda:
            cuentas = cuentas.filter(Q(email__icontains=busqueda) | Q(username__icontains=busqueda))
        return cuentas


class VistaCierresGlobal(ListaPlataforma):
    template_name = "plataforma/cierres.html"
    context_object_name = "cierres"

    def get_queryset(self):
        cierres = SolicitudCierre.objects.select_related("organizacion", "solicitada_por", "resuelta_por")
        estado = self.request.GET.get("estado", SolicitudCierre.Estado.PENDIENTE)
        if estado in SolicitudCierre.Estado.values:
            cierres = cierres.filter(estado=estado)
        return cierres

    def get_context_data(self, **kwargs):
        return {
            **super().get_context_data(**kwargs), "estados": SolicitudCierre.Estado.choices,
            "filtro_estado": self.request.GET.get("estado", "pendiente"),
        }


class VistaCasaGlobal(PlataformaMixin, TemplateView):
    template_name = "plataforma/casa.html"

    def get_context_data(self, **kwargs):
        casa = get_object_or_404(Organizacion, pk=kwargs["pk"])
        return super().get_context_data(
            casa=casa, integrantes=casa.membresias.filter(activa=True).count(),
            acciones=[accion for accion, (origen, _) in TRANSICIONES.items() if casa.estado == origen],
            pendiente=casa.cierres.filter(estado=SolicitudCierre.Estado.PENDIENTE).first(),
            puede_cerrar=casa.estado in (Organizacion.Estado.APROBADA, Organizacion.Estado.SUSPENDIDA),
            eliminar=permite_eliminar(casa), historial=casa.auditoria.select_related("actor", "cuenta")[:20],
            cierres=casa.cierres.select_related("solicitada_por", "resuelta_por")[:20],
            **kwargs,
        )


class AccionGlobal(PlataformaMixin, View):
    http_method_names = ["post"]

    def post(self, request, accion, pk, solicitud_id=None):
        if accion not in self.acciones:
            raise Http404
        form = Motivo(request.POST)
        if not form.is_valid():
            return render(request, "plataforma/error.html", {"errores": [error for lista in form.errors.values() for error in lista]}, status=400)
        try:
            destino = self.aplicar(request.user, pk, accion, form.cleaned_data, solicitud_id)
        except ValidationError as error:
            return render(request, "plataforma/error.html", {"errores": error.messages}, status=400)
        messages.success(request, "La acción quedó registrada en la auditoría.")
        return destino


class AccionCasaGlobal(AccionGlobal):
    acciones = {*TRANSICIONES, "archivar", "eliminar", "rechazar_cierre"}

    def aplicar(self, actor, pk, accion, datos, solicitud_id):
        if accion in TRANSICIONES:
            if solicitud_id:
                raise Http404
            moderar_casa(actor, pk, accion, datos["motivo"])
        else:
            resolver_cierre(actor, pk, solicitud_id, accion, datos["motivo"], datos["confirmacion"])
        return redirect("plataforma:casas") if accion == "eliminar" else redirect("plataforma:casa", pk=pk)


class AccionCuentaGlobal(AccionGlobal):
    acciones = {"activar", "desactivar"}

    def aplicar(self, actor, pk, accion, datos, solicitud_id):
        gestionar_cuenta(actor, pk, accion == "activar", datos["motivo"])
        return redirect("plataforma:usuarios")


class VistaConfiguracion(LoginRequiredMixin, OrganizacionMixin, TemplateView):
    requiere_administrador = True
    template_name = "organizaciones/configuracion.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            datos=DatosCasa(instance=self.organizacion),
            integrantes=self.organizacion.membresias.filter(activa=True, usuario__is_active=True)
            .exclude(pk=self.membresia.pk).select_related("usuario").order_by("usuario__email"),
            pendiente=self.organizacion.cierres.filter(estado=SolicitudCierre.Estado.PENDIENTE).first(),
            cierres=self.organizacion.cierres.select_related("solicitada_por", "resuelta_por")[:20],
            **kwargs,
        )

    def post(self, request, slug):
        accion = request.POST.get("accion")
        form = DatosCasa(request.POST) if accion == "guardar" else Motivo(request.POST)
        try:
            if accion == "transferir":
                destino = forms.UUIDField().clean(request.POST.get("destino"))
                transferir_casa(self.membresia, destino)
                messages.success(request, "Se transfirió tu rol administrativo.")
                return redirect("organizaciones:detalle", slug=slug)
            if not form.is_valid():
                return render(request, "plataforma/error.html", {"errores": [error for lista in form.errors.values() for error in lista]}, status=400)
            if accion == "guardar":
                configurar_casa(self.membresia, **form.cleaned_data)
            elif accion == "solicitar":
                solicitar_cierre(self.membresia, form.cleaned_data["motivo"])
            elif accion == "cancelar":
                solicitud_id = forms.UUIDField().clean(request.POST.get("solicitud"))
                cancelar_cierre(self.membresia, solicitud_id, form.cleaned_data["motivo"])
            else:
                raise Http404
        except ValidationError as error:
            return render(request, "plataforma/error.html", {"errores": error.messages}, status=400)
        messages.success(request, "Configuración actualizada.")
        return redirect("organizaciones:configuracion", slug=slug)
