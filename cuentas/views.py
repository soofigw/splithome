from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.urls import reverse_lazy
from django.views.generic import FormView

from .forms import FormularioPerfil


class VistaPerfil(LoginRequiredMixin, FormView):
    template_name = "cuentas/perfil.html"
    form_class = FormularioPerfil
    success_url = reverse_lazy("cuentas:perfil")

    def get_initial(self):
        usuario = self.request.user
        return {"first_name": usuario.first_name, "last_name": usuario.last_name}

    def get_context_data(self, **kwargs):
        usuario = self.request.user
        proveedores = SocialAccount.objects.filter(user=usuario).order_by("provider").values_list(
            "provider", flat=True,
        ).distinct()
        etiquetas = {"github": "GitHub", "google": "Google"}
        return super().get_context_data(
            correo_verificado=bool(usuario.email) and EmailAddress.objects.filter(
                user=usuario, email__iexact=usuario.email, verified=True,
            ).exists(),
            cuentas_vinculadas=[etiquetas.get(proveedor, proveedor.capitalize()) for proveedor in proveedores],
            **kwargs,
        )

    def form_valid(self, form):
        actualizados = get_user_model().objects.filter(pk=self.request.user.pk, is_active=True).update(
            **{campo: form.cleaned_data[campo] for campo in ("first_name", "last_name")},
        )
        if not actualizados:
            raise PermissionDenied
        messages.success(self.request, "Guardamos tus cambios.")
        return super().form_valid(form)
