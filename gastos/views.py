from pathlib import Path

from django.contrib import messages
from django.forms import Form
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import redirect, render
from django.views import View
from django.views.generic import FormView, ListView, TemplateView

from organizaciones.mixins import OrganizacionMixin
from organizaciones.models import Membresia

from .archivos import TIPOS_ARCHIVO
from .forms import FormularioCategoria, FormularioFiltros, FormularioGasto
from .models import Categoria, Gasto, Liquidacion
from .saldos import membresias_con_saldo, proponer_liquidaciones
from .servicios import acciones_disponibles, cambiar_estado, guardar_categoria, guardar_gasto, puede_editar, salir_de_casa


class VistaDeCasa(LoginRequiredMixin, OrganizacionMixin):
    """Carga la membresía o devuelve 404 antes de consultar sus objetos."""


class VistaGastos(VistaDeCasa, ListView):
    template_name = "gastos/lista.html"
    context_object_name = "gastos"
    paginate_by = 12

    def get_queryset(self):
        self.filtros = FormularioFiltros(self.request.GET, organizacion=self.organizacion)
        gastos = Gasto.objects.filter(organizacion=self.organizacion).select_related(
            "categoria", "pagador__usuario"
        )
        if not self.filtros.is_valid():
            return gastos.none()
        datos = self.filtros.cleaned_data
        if datos["q"]:
            gastos = gastos.filter(
                Q(descripcion__unaccent__icontains=datos["q"])
                | Q(categoria__nombre__unaccent__icontains=datos["q"])
            )
        for campo, lookup in (
            ("categoria", "categoria"), ("estado", "estado"), ("pagador", "pagador"),
            ("desde", "fecha__gte"), ("hasta", "fecha__lte"),
        ):
            if datos[campo]:
                gastos = gastos.filter(**{lookup: datos[campo]})
        return gastos

    def get_context_data(self, **kwargs):
        return super().get_context_data(filtros=self.filtros, **kwargs)


class VistaDetalleGasto(VistaDeCasa, TemplateView):
    template_name = "gastos/detalle.html"

    def get_context_data(self, **kwargs):
        gasto = self.objeto_de_organizacion(
            Gasto.objects.select_related("categoria", "pagador__usuario", "autor__usuario"),
            pk=kwargs["pk"],
        )
        return super().get_context_data(
            gasto=gasto, editar=puede_editar(gasto, self.membresia),
            acciones=acciones_disponibles(gasto, self.membresia),
            repartos=gasto.repartos.select_related("participante__usuario").order_by("participante_id"),
            historial=gasto.historial.select_related("actor__usuario"),
            **kwargs,
        )


class VistaFormularioGasto(VistaDeCasa, FormView):
    template_name = "gastos/formulario.html"
    form_class = FormularioGasto

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        self.gasto = None
        if "pk" in self.kwargs:
            self.gasto = self.objeto_de_organizacion(Gasto.objects.all(), pk=self.kwargs["pk"])
            if not puede_editar(self.gasto, self.membresia):
                raise PermissionDenied
        return {**kwargs, "membresia": self.membresia, "gasto": self.gasto}

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["gasto"] = self.gasto
        return context

    def form_valid(self, form):
        try:
            gasto = guardar_gasto(
                self.membresia, gasto_id=self.gasto.pk if self.gasto else None, **form.valores_gasto
            )
        except ValidationError as error:
            form.add_error(None, error)
            return self.form_invalid(form)
        messages.success(self.request, "Gasto guardado.")
        return redirect("gastos:detalle", slug=self.organizacion.slug, pk=gasto.pk)


class VistaEstadoGasto(VistaDeCasa, View):
    def post(self, request, slug, pk, accion):
        try:
            gasto = cambiar_estado(self.membresia, pk, accion, request.POST.get("comentario", ""))
        except ValidationError as error:
            return render(request, "gastos/accion_invalida.html", {
                "errores": error.messages, "organizacion": self.organizacion,
                "membresia_actual": self.membresia, "gasto_id": pk,
            }, status=400)
        messages.success(request, f"Estado del gasto: {gasto.get_estado_display()}.")
        return redirect("gastos:detalle", slug=slug, pk=pk)


class VistaTicket(VistaDeCasa, View):
    miniatura = False

    def get(self, request, slug, pk):
        gasto = self.objeto_de_organizacion(Gasto.objects.all(), pk=pk)
        archivo = gasto.miniatura if self.miniatura else gasto.ticket
        if not archivo:
            raise Http404
        extension = Path(archivo.name).suffix.lstrip(".")
        try:
            contenido = archivo.open("rb")
        except FileNotFoundError as error:
            raise Http404 from error
        respuesta = FileResponse(
            contenido, as_attachment=not self.miniatura, content_type=TIPOS_ARCHIVO[extension],
            filename=f"{'miniatura' if self.miniatura else 'ticket'}.{extension}",
        )
        respuesta["Cache-Control"] = "private, no-store"
        respuesta["X-Content-Type-Options"] = "nosniff"
        return respuesta


class VistaSaldos(VistaDeCasa, TemplateView):
    template_name = "gastos/saldos.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            saldos=membresias_con_saldo(self.organizacion).filter(activa=True),
            **kwargs,
        )


class VistaLiquidaciones(VistaDeCasa, TemplateView):
    template_name = "gastos/liquidaciones.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            pagos=proponer_liquidaciones(list(membresias_con_saldo(self.organizacion))),
            liquidacion_abierta=Liquidacion.objects.filter(
                organizacion=self.organizacion, estado__in=Liquidacion.ESTADOS_ABIERTOS
            ).exists(),
            **kwargs,
        )


class VistaSalir(VistaDeCasa, FormView):
    template_name = "gastos/salir.html"

    form_class = Form

    def form_valid(self, form):
        try:
            salir_de_casa(self.membresia)
        except ValidationError as error:
            form.add_error(None, error)
            return self.form_invalid(form)
        messages.success(self.request, "Saliste de la casa.")
        return redirect("organizaciones:lista")


class VistaCategorias(VistaDeCasa, ListView):
    requiere_administrador = True
    template_name = "gastos/categorias.html"
    context_object_name = "categorias"

    def get_queryset(self):
        return Categoria.objects.filter(organizacion=self.organizacion)


class VistaFormularioCategoria(VistaDeCasa, FormView):
    template_name = "gastos/categoria_formulario.html"
    form_class = FormularioCategoria

    def get_initial(self):
        self.categoria = None
        if "pk" in self.kwargs:
            self.categoria = self.objeto_de_organizacion(Categoria.objects.all(), pk=self.kwargs["pk"])
        if self.membresia.rol != Membresia.Rol.ADMINISTRADOR:
            raise PermissionDenied
        if self.categoria:
            return {"nombre": self.categoria.nombre, "activa": self.categoria.activa}
        return super().get_initial()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["categoria"] = self.categoria
        return context

    def form_valid(self, form):
        try:
            guardar_categoria(
                self.membresia, categoria_id=self.categoria.pk if self.categoria else None, **form.cleaned_data
            )
        except ValidationError as error:
            form.add_error("nombre", error)
            return self.form_invalid(form)
        messages.success(self.request, "Categoría guardada.")
        return redirect("gastos:categorias", slug=self.organizacion.slug)
