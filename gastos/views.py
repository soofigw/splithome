import csv
import logging
from decimal import Decimal
from pathlib import Path

from django.contrib import messages
from django.forms import Form
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponse, StreamingHttpResponse
from django.shortcuts import redirect, render
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.views.generic import FormView, ListView, TemplateView

from organizaciones.mixins import OrganizacionMixin
from organizaciones.models import Membresia

from .archivos import TIPOS_ARCHIVO
from .dashboard import FiltroPeriodo, gastos_del_periodo
from .envios import id_del_envio
from .forms import FormularioCategoria, FormularioFiltros, FormularioGasto
from .liquidaciones import (
    abrir_checkout, cerrar_checkout, opciones_de_pago, procesar_evento, reservar_pago, resolver_ajuste,
)
from .models import Categoria, Gasto, Liquidacion
from .saldos import PagoPropuesto, capacidad_de_pago, membresias_con_capacidad, membresias_con_saldo
from .servicios import (
    acciones_disponibles, cambiar_estado, eliminar_categoria, guardar_categoria, guardar_gasto, puede_editar,
    salir_de_casa,
)

from .stripe_checkout import StripeDatosInvalidos, StripeNoDisponible, stripe_habilitado, verificar_evento


logger = logging.getLogger(__name__)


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


def _texto_csv(valor):
    if valor.startswith(("\t", "\r", "\n")) or valor.lstrip(" \t\r\n\v\f\u00a0\u200b\ufeff").startswith(
        ("=", "+", "-", "@", "＝", "＋", "－", "＠")
    ):
        return "'" + valor
    return valor


class _FilaCSV:
    def write(self, texto):
        return texto


class VistaExportarGastos(VistaDeCasa, View):
    def get(self, request, slug):
        filtro = FiltroPeriodo(request.GET)
        if not filtro.is_valid():
            return HttpResponse("Selecciona un mes y un año válidos.", status=400)
        gastos = gastos_del_periodo(self.organizacion, filtro).select_related(
            "categoria", "pagador__usuario"
        ).order_by("fecha", "pk")
        periodo = filtro.rango()[0].strftime("%Y-%m") if filtro.cleaned_data["mes"] else str(
            filtro.cleaned_data["anio"]
        )
        respuesta = StreamingHttpResponse(self.filas(gastos), content_type="text/csv; charset=utf-8")
        respuesta["Content-Disposition"] = f'attachment; filename="gastos-{slug}-{periodo}.csv"'
        respuesta["Cache-Control"] = "private, no-store"
        return respuesta

    @staticmethod
    def filas(gastos):
        escritor = csv.writer(_FilaCSV(), quoting=csv.QUOTE_ALL)
        yield "\ufeff" + escritor.writerow(
            ["Fecha", "Descripción", "Categoría", "Pagador", "Importe MXN", "Estado", "Modalidad"]
        )
        for gasto in gastos.iterator(chunk_size=500):
            yield escritor.writerow([
                gasto.fecha.isoformat(), _texto_csv(gasto.descripcion), _texto_csv(gasto.categoria.nombre),
                _texto_csv(gasto.pagador.usuario.email), f"{Decimal(gasto.importe_centavos) / 100:.2f}",
                gasto.get_estado_display(), gasto.get_modalidad_display(),
            ])


class VistaDetalleGasto(VistaDeCasa, TemplateView):
    template_name = "gastos/detalle.html"

    def get_context_data(self, **kwargs):
        gasto = self.objeto_de_organizacion(
            Gasto.objects.select_related("categoria", "pagador__usuario", "autor__usuario"),
            pk=kwargs["pk"],
        )
        return super().get_context_data(
            gasto=gasto, editar=not self.casa_archivada and puede_editar(gasto, self.membresia),
            acciones=[] if self.casa_archivada else acciones_disponibles(gasto, self.membresia),
            repartos=gasto.repartos.select_related("participante__usuario").order_by("participante_id"),
            historial=gasto.historial.select_related("actor__usuario"),
            **kwargs,
        )


class VistaFormularioGasto(VistaDeCasa, FormView):
    template_name = "gastos/formulario.html"
    form_class = FormularioGasto
    solo_casa_activa = True

    def post(self, request, *args, **kwargs):
        if "pk" not in kwargs:
            try:
                envio_id = id_del_envio(request.POST.get("envio", ""), self.membresia)
            except ValidationError:
                pass  # El formulario muestra el error en su campo oculto.
            else:
                if Gasto.objects.filter(
                    pk=envio_id, organizacion=self.organizacion, autor=self.membresia,
                ).exists():
                    return redirect("gastos:detalle", slug=self.organizacion.slug, pk=envio_id)
        return super().post(request, *args, **kwargs)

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
                self.membresia, gasto_id=self.gasto.pk if self.gasto else None,
                envio_id=form.cleaned_data.get("envio"), **form.valores_gasto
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
        saldos = list(membresias_con_saldo(self.organizacion).filter(activa=True))
        return super().get_context_data(
            saldos=saldos,
            saldo_personal=next((miembro.saldo for miembro in saldos if miembro.pk == self.membresia.pk), 0),
            **kwargs,
        )


class VistaLiquidaciones(VistaDeCasa, TemplateView):
    template_name = "gastos/liquidaciones.html"

    def get_context_data(self, **kwargs):
        miembros = {m.pk: m for m in membresias_con_capacidad(self.organizacion)}
        actual = miembros[self.membresia.pk]
        opciones = [] if self.casa_archivada else list(opciones_de_pago(self.organizacion, miembros.values()))
        disponible = sum(
            opcion.pago.importe_centavos for opcion in opciones
            if actual.pk in (opcion.pago.deudor.pk, opcion.pago.acreedor.pk)
        )
        liquidaciones = Liquidacion.objects.filter(organizacion=self.organizacion).select_related(
            "deudor__usuario", "acreedor__usuario"
        ).order_by("-creada_en", "pk")
        abiertas = []
        for pago in liquidaciones.filter(estado__in=Liquidacion.ESTADOS_ABIERTOS):
            reemplazo = None
            if pago.deudor_id == actual.pk and pago.estado == Liquidacion.Estado.RESERVADA:
                acreedor = miembros[pago.acreedor_id]
                maximo = capacidad_de_pago(actual, acreedor, liberar=pago.importe_centavos)
                if maximo:
                    reemplazo = PagoPropuesto(actual, acreedor, maximo)
            abiertas.append({"pago": pago, "reemplazo": reemplazo})
        return super().get_context_data(
            pagos=[opcion.pago for opcion in opciones], opciones=opciones,
            abiertas=abiertas, saldo_personal=actual.saldo,
            reservado=actual.reservado_saliente + actual.reservado_entrante,
            disponible=disponible,
            historial=Paginator(liquidaciones, 20).get_page(self.request.GET.get("page")),
            stripe_disponible=stripe_habilitado(),
            **kwargs,
        )


class VistaIniciarPago(VistaDeCasa, View):
    def post(self, request, slug):
        try:
            liquidacion = reservar_pago(
                self.membresia, request.POST.get("propuesta", ""), request.POST.get("metodo", ""),
                request.POST.get("importe"),
            )
        except (ValidationError, StripeNoDisponible) as error:
            messages.error(request, error.messages[0] if isinstance(error, ValidationError) else str(error))
        else:
            if liquidacion.estado not in Liquidacion.ESTADOS_ABIERTOS:
                messages.info(request, "Esta solicitud ya se procesó. Consulta su estado en el historial.")
            elif liquidacion.metodo == Liquidacion.Metodo.MANUAL:
                messages.success(request, "Ajuste de prueba solicitado. La otra persona debe confirmarlo.")
            else:
                return _ir_a_checkout(request, self.membresia, liquidacion.pk)
        return redirect("gastos:liquidaciones", slug=slug)


class VistaContinuarPago(VistaDeCasa, View):
    def post(self, request, slug, pk):
        return _ir_a_checkout(request, self.membresia, pk)


class VistaCerrarCheckout(VistaDeCasa, View):
    def post(self, request, slug, pk, accion):
        if accion not in ("cancelar", "cambiar"):
            raise Http404
        cambio = (
            (request.POST.get("importe", ""), request.POST.get("metodo", ""))
            if accion == "cambiar" else None
        )
        try:
            anterior, nueva = cerrar_checkout(self.membresia, pk, cambio=cambio)
        except ValidationError as error:
            messages.error(request, error.messages[0])
        except StripeNoDisponible as error:
            messages.warning(request, str(error))
        except StripeDatosInvalidos:
            logger.error("Stripe devolvió una sesión que no coincide con la liquidación %s.", pk)
            messages.error(request, "No se pudo validar Checkout. La reserva sigue protegida.")
        else:
            estado = Liquidacion.Estado
            if nueva:
                messages.success(request, "El Checkout anterior se cerró. Continúa con el nuevo importe o método.")
                return _ir_a_checkout(request, self.membresia, nueva.pk)
            if anterior.estado == estado.CONFIRMADA:
                messages.success(request, "Stripe ya confirmó el pago y el saldo se actualizó.")
            elif anterior.estado == estado.PENDIENTE:
                messages.warning(request, "Hay una referencia OXXO pendiente. Espera su resolución en Stripe.")
            else:
                messages.info(request, "El Checkout anterior está cerrado. Revisa el historial y las propuestas vigentes.")
        return redirect("gastos:liquidaciones", slug=slug)


def _ir_a_checkout(request, membresia, liquidacion_id):
    try:
        url = abrir_checkout(membresia, liquidacion_id)
    except StripeNoDisponible as error:
        messages.warning(request, str(error))
    except StripeDatosInvalidos:
        logger.error("Stripe devolvió una sesión que no coincide con la liquidación %s.", liquidacion_id)
        messages.error(request, "No se pudo validar Checkout. La reserva sigue protegida.")
    else:
        if url:
            return redirect(url)
        messages.info(request, "Consulta el estado de la liquidación en el historial.")
    return redirect("gastos:liquidaciones", slug=membresia.organizacion.slug)


class VistaRetornoPago(VistaDeCasa, TemplateView):
    template_name = "gastos/retorno_pago.html"

    def get_context_data(self, **kwargs):
        pago = self.objeto_de_organizacion(Liquidacion.objects.all(), pk=kwargs["pk"])
        if pago.deudor_id != self.membresia.pk:
            raise PermissionDenied
        return super().get_context_data(pago=pago, **kwargs)


class VistaResolverAjuste(VistaDeCasa, View):
    def post(self, request, slug, pk, accion):
        if accion not in ("confirmar", "cancelar"):
            raise Http404
        try:
            resolver_ajuste(self.membresia, pk, confirmar=accion == "confirmar")
        except ValidationError as error:
            messages.error(request, error.messages[0])
        else:
            mensaje = "Ajuste de prueba confirmado." if accion == "confirmar" else "Ajuste cancelado."
            messages.success(request, mensaje)
        return redirect("gastos:liquidaciones", slug=slug)


@csrf_exempt
@require_POST
def webhook_stripe(request):
    try:
        evento = verificar_evento(request.body, request.headers.get("Stripe-Signature", ""))
        procesar_evento(evento)
    except StripeDatosInvalidos as error:
        logger.warning("Webhook de Stripe rechazado: %s", error)
        return HttpResponse(status=400)
    except StripeNoDisponible as error:
        logger.warning("Webhook de Stripe pendiente de reintento: %s", error)
        return HttpResponse(status=503)
    return HttpResponse(status=200)


class VistaSalir(VistaDeCasa, FormView):
    template_name = "gastos/salir.html"

    form_class = Form
    solo_casa_activa = True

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
    solo_casa_activa = True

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
        context["categoria_en_uso"] = self.categoria is not None and self.categoria.gasto_set.exists()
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


class VistaEliminarCategoria(VistaDeCasa, View):
    solo_casa_activa = True

    def post(self, request, slug, pk):
        try:
            eliminar_categoria(self.membresia, pk)
        except ValidationError as error:
            messages.warning(request, error.messages[0])
            return redirect("gastos:categoria_editar", slug=slug, pk=pk)
        messages.success(request, "Categoría eliminada.")
        return redirect("gastos:categorias", slug=slug)
