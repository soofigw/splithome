from allauth.account.adapter import DefaultAccountAdapter
from django.urls import reverse

from organizaciones.permisos import administra_plataforma


class AdaptadorCuenta(DefaultAccountAdapter):
    def get_login_redirect_url(self, request):
        if administra_plataforma(request.user):
            return reverse("plataforma:inicio")
        return super().get_login_redirect_url(request)
