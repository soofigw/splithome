from django.contrib import messages
from django.core.cache import cache
from django.http import HttpResponse
from django.template.response import TemplateResponse
from django.utils.cache import add_never_cache_headers
from django.views.generic import TemplateView

from .indicadores import VIGENCIA, total_casas_publico, version_publica


class VistaInicio(TemplateView):
    template_name = "inicio.html"

    def get_context_data(self, **kwargs):
        version = kwargs.pop("version_publica", None)
        return super().get_context_data(casas_aprobadas=total_casas_publico(version), **kwargs)

    def get(self, request, *args, **kwargs):
        if request.user.is_authenticated or len(messages.get_messages(request)):
            respuesta = super().get(request, *args, **kwargs)
            add_never_cache_headers(respuesta)
            return respuesta

        version = version_publica()
        clave = f"inicio:html:v1:{version}"
        contenido = cache.get(clave)
        if contenido is not None:
            return HttpResponse(contenido)

        # Sin request ni procesadores de contexto. Guardamos solo bytes, nunca cabeceras.
        respuesta = TemplateResponse(
            None, self.template_name, self.get_context_data(version_publica=version, **kwargs)
        )
        def guardar_html(renderizada):
            cache.add(clave, renderizada.content, timeout=VIGENCIA)

        respuesta.add_post_render_callback(guardar_html)
        return respuesta
