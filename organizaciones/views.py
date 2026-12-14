import logging
from smtplib import SMTPException

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import EmailMultiAlternatives
from django.db import IntegrityError
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.generic import FormView, ListView, TemplateView

from gastos.dashboard import FiltroPeriodo, resumen_de_casa

from .forms import FormularioInvitacion, FormularioOrganizacion
from .mixins import OrganizacionMixin
from .models import Membresia, Organizacion
from .servicios import (
    aceptar_invitacion,
    buscar_invitacion,
    correo_verificado,
    emitir_invitacion,
    registrar_organizacion,
)

logger = logging.getLogger(__name__)


class VistaOrganizaciones(LoginRequiredMixin, ListView):
    template_name = "organizaciones/lista.html"
    context_object_name = "membresias"

    def get_queryset(self):
        return (
            Membresia.objects.filter(usuario=self.request.user, activa=True)
            .select_related("organizacion")
            .order_by("organizacion__nombre", "organizacion__slug")
        )


class VistaRegistrarOrganizacion(LoginRequiredMixin, FormView):
    template_name = "organizaciones/registrar.html"
    form_class = FormularioOrganizacion

    def form_valid(self, form):
        try:
            registrar_organizacion(form, self.request.user)
        except IntegrityError:
            if not Organizacion.objects.filter(slug=form.cleaned_data["slug"]).exists():
                raise
            form.add_error("slug", "Ya existe una casa con ese identificador.")
            return self.form_invalid(form)
        messages.success(self.request, "Registraste la casa. El acceso se habilitará al aprobarla.")
        return redirect("organizaciones:lista")


class VistaOrganizacion(LoginRequiredMixin, OrganizacionMixin, TemplateView):
    template_name = "organizaciones/detalle.html"

    def get_context_data(self, **kwargs):
        filtro = FiltroPeriodo(self.request.GET)
        resumen = resumen_de_casa(self.organizacion, self.membresia, filtro) if filtro.is_valid() else None
        return super().get_context_data(filtro=filtro, resumen=resumen, **kwargs)


class VistaIntegrantes(LoginRequiredMixin, OrganizacionMixin, TemplateView):
    template_name = "organizaciones/integrantes.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            miembros=self.organizacion.membresias.filter(activa=True)
            .select_related("usuario").order_by("usuario__email", "pk"),
            **kwargs,
        )


class VistaInvitar(LoginRequiredMixin, OrganizacionMixin, FormView):
    template_name = "organizaciones/invitar.html"
    form_class = FormularioInvitacion
    requiere_administrador = True
    solo_casa_activa = True

    def form_valid(self, form):
        correo = form.cleaned_data["correo"].lower()
        rol = form.cleaned_data["rol"]
        try:
            token = emitir_invitacion(self.organizacion, self.request.user, correo, rol)
        except ValidationError as error:
            form.add_error("correo", error)
            return self.form_invalid(form)

        enlace = self.request.build_absolute_uri(
            reverse("organizaciones:aceptar", kwargs={"token": token})
        )
        contexto = {
            "organizacion": self.organizacion,
            "enlace": enlace,
            "rol": Membresia.Rol(rol).label,
        }
        correo_invitacion = EmailMultiAlternatives(
            "Invitación a una casa en SplitHome",
            render_to_string("organizaciones/correos/invitacion.txt", contexto),
            to=[correo],
        )
        correo_invitacion.attach_alternative(
            render_to_string("organizaciones/correos/invitacion.html", contexto), "text/html"
        )
        try:
            enviado = correo_invitacion.send()
        except (OSError, SMTPException):
            logger.warning("Falló el envío de una invitación de SplitHome", exc_info=True)
            enviado = 0
        if enviado != 1:
            form.add_error(None, "No pudimos enviar el correo. Intenta enviarlo de nuevo.")
            return self.form_invalid(form)

        messages.success(self.request, "Invitación enviada. El enlace vence en tres días.")
        return redirect("organizaciones:detalle", slug=self.organizacion.slug)


@method_decorator(never_cache, name="dispatch")
class VistaAceptarInvitacion(LoginRequiredMixin, View):
    def dispatch(self, request, *args, **kwargs):
        respuesta = super().dispatch(request, *args, **kwargs)
        # Chrome envía Origin: null con no-referrer al enviar un formulario.
        # strict-origin conserva el origen HTTPS sin divulgar el token de la URL.
        respuesta["Referrer-Policy"] = "strict-origin"
        return respuesta

    def get(self, request, token):
        invitacion = buscar_invitacion(token)
        if not correo_verificado(request.user, invitacion.correo):
            raise PermissionDenied("Inicia sesión con la cuenta que verificó el correo invitado.")
        if not invitacion.disponible:
            return render(request, "organizaciones/invitacion_invalida.html", status=410)
        return render(request, "organizaciones/aceptar.html", {"invitacion": invitacion})

    def post(self, request, token):
        try:
            organizacion = aceptar_invitacion(token, request.user)
        except ValidationError:
            return render(request, "organizaciones/invitacion_invalida.html", status=410)
        messages.success(request, f"Ya formas parte de {organizacion.nombre}.")
        return redirect("organizaciones:detalle", slug=organizacion.slug)
