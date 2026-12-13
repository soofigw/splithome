from django.views.generic import TemplateView

from .indicadores import total_casas_publico


class VistaInicio(TemplateView):
    template_name = "inicio.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(casas_aprobadas=total_casas_publico(), **kwargs)
