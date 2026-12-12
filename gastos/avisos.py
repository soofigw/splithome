from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse


def _avisar(tipo, asunto, destinatarios, contexto):
    correo = EmailMultiAlternatives(
        asunto, render_to_string(f"gastos/correos/{tipo}.txt", contexto),
        to=list(dict.fromkeys(destinatarios)),
    )
    correo.attach_alternative(
        render_to_string(f"gastos/correos/{tipo}.html", contexto), "text/html"
    )
    correo.send()


def avisar_gasto_devuelto(gasto, comentario):
    enlace = settings.SPLITHOME_URL + reverse(
        "gastos:detalle", args=[gasto.organizacion.slug, gasto.pk]
    )
    _avisar("gasto_devuelto", "Corrige un gasto en SplitHome", [gasto.autor.usuario.email], {
        "gasto": gasto, "comentario": comentario, "enlace": enlace,
    })


def avisar_liquidacion_confirmada(liquidacion):
    enlace = settings.SPLITHOME_URL + reverse(
        "gastos:liquidaciones", args=[liquidacion.organizacion.slug]
    )
    _avisar(
        "liquidacion_confirmada", "Liquidación de prueba confirmada en SplitHome",
        [liquidacion.deudor.usuario.email, liquidacion.acreedor.usuario.email],
        {"liquidacion": liquidacion, "enlace": enlace},
    )
