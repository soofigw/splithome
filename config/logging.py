import logging


class MotivoCSRFSinDatos(logging.Filter):
    """Conserva el diagnóstico y omite la ruta y las cabeceras de la solicitud."""

    def filter(self, record):
        razon = record.args[0] if record.args else ""
        if razon.startswith("Origin checking failed - null "):
            motivo = "origen_nulo"
        elif razon.startswith("Origin checking failed"):
            motivo = "origen_no_confiable"
        elif "no Referer" in razon:
            motivo = "referer_ausente"
        elif razon.startswith("Referer checking failed"):
            motivo = "referer_no_valido"
        elif razon == "CSRF cookie not set.":
            motivo = "cookie_ausente"
        elif razon == "CSRF token missing.":
            motivo = "token_ausente"
        elif razon.startswith("CSRF"):
            motivo = "token_o_cookie_invalido"
        else:
            motivo = "verificacion_fallida"

        record.msg = "Solicitud rechazada por CSRF. motivo=%s"
        record.args = (motivo,)
        return True
