import hashlib
import unicodedata

from django import template

from cuentas.presentacion import nombre_persona


register = template.Library()


register.filter(nombre_persona)


@register.filter
def iniciales(usuario):
    nombre = usuario.first_name.split()
    apellido = usuario.last_name.split()
    if nombre and apellido:
        return (nombre[0][0] + apellido[0][0]).upper()
    partes = nombre or apellido
    if partes:
        return "".join(palabra[0] for palabra in partes[:2]).upper()
    return nombre_persona(usuario)[:1].upper()


def tono_de(clave):
    return hashlib.blake2s(str(clave).encode(), digest_size=1).digest()[0] % 6


@register.filter
def tono_persona(usuario):
    return usuario.pk % 6


@register.filter
def tono_categoria(nombre):
    return {"home": 0, "basket": 3, "comida": 5, "bolt": 2, "car": 5, "sparkle": 1, "star": 4}.get(
        icono_categoria(nombre), tono_de(nombre.casefold())
    )


@register.filter
def icono_categoria(nombre):
    texto = "".join(c for c in unicodedata.normalize("NFD", nombre.casefold()) if not unicodedata.combining(c))
    for palabras, icono in (
        (("renta", "vivienda", "casa"), "home"),
        (("super", "despensa", "abarrotes"), "basket"),
        (("comida", "cena", "restaurante", "taco", "pizza", "cafeteria"), "comida"),
        (("alimento",), "basket"),
        (("luz", "gas", "servicio", "internet", "agua"), "bolt"),
        (("transporte", "viaje", "gasolina"), "car"),
        (("limpieza", "mantenimiento"), "sparkle"),
        (("entretenimiento", "salida", "ocio"), "star"),
    ):
        if any(palabra in texto for palabra in palabras):
            return icono
    return "tag"
