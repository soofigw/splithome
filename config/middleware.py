from django.utils.cache import add_never_cache_headers


class PaginasPrivadasSinCache:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        respuesta = self.get_response(request)
        autenticacion = request.path_info.startswith("/cuentas/")
        vista = request.resolver_match
        if autenticacion or (vista and vista.app_name in {"organizaciones", "gastos", "admin", "plataforma"}):
            directivas = {valor.strip().lower() for valor in respuesta.get("Cache-Control", "").split(",")}
            if "no-store" not in directivas:
                add_never_cache_headers(respuesta)
        if autenticacion:
            # El parámetro next puede contener el enlace secreto de una invitación.
            respuesta.setdefault("Referrer-Policy", "strict-origin")
        return respuesta
