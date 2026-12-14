from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from organizaciones.models import Organizacion

from .avisos import avisar_liquidacion_confirmada
from .models import EventoStripe, Liquidacion
from .saldos import PagoPropuesto, membresias_con_saldo, proponer_liquidaciones
from .servicios import bloquear_casa, bloquear_organizacion
from .stripe_checkout import (
    APP_STRIPE, EVENTOS_STRIPE, VIGENCIA_CHECKOUT, StripeDatosInvalidos, StripeNoDisponible,
    crear_sesion, metadata_liquidacion, recuperar_sesion, stripe_habilitado, url_checkout,
)


Estado = Liquidacion.Estado
Metodo = Liquidacion.Metodo
MINIMO_STRIPE = 1000
MAXIMO_TARJETA = 99_999_999
MAXIMO_OXXO = 1_000_000
FIRMA_PROPUESTA = "gastos.propuesta-liquidacion.v1"


@dataclass(frozen=True)
class OpcionPago:
    pago: PagoPropuesto
    token: str
    metodos: tuple[str, ...]


def metodos_para_importe(importe):
    if importe < MINIMO_STRIPE:
        return (Metodo.MANUAL,)
    if importe <= MAXIMO_OXXO:
        return (Metodo.TARJETA, Metodo.OXXO)
    if importe <= MAXIMO_TARJETA:
        return (Metodo.TARJETA,)
    return ()


def opciones_de_pago(casa):
    for pago in proponer_liquidaciones(list(membresias_con_saldo(casa))):
        datos = [str(casa.pk), str(pago.deudor.pk), str(pago.acreedor.pk), pago.importe_centavos]
        yield OpcionPago(
            pago, signing.dumps(datos, salt=FIRMA_PROPUESTA), metodos_para_importe(pago.importe_centavos)
        )


@transaction.atomic
def reservar_pago(membresia, token, metodo):
    try:
        casa_id, deudor_id, acreedor_id, importe = signing.loads(
            token, salt=FIRMA_PROPUESTA, max_age=1800
        )
    except (signing.BadSignature, ValueError, TypeError) as error:
        raise ValidationError("La propuesta venció o no es válida. Recarga las liquidaciones.") from error
    if str(membresia.organizacion_id) != casa_id:
        raise Http404
    if str(membresia.pk) != deudor_id:
        raise PermissionDenied

    casa, deudor = bloquear_casa(membresia)
    acreedor = get_object_or_404(casa.membresias, pk=acreedor_id, activa=True)
    vigente = any(
        pago.deudor.pk == deudor.pk and pago.acreedor.pk == acreedor.pk
        and pago.importe_centavos == importe
        for pago in proponer_liquidaciones(list(membresias_con_saldo(casa)))
    )
    if not vigente:
        raise ValidationError("La propuesta cambió. Revisa los saldos y el importe actual.")
    if metodo not in metodos_para_importe(importe):
        raise ValidationError("El importe está fuera del límite de ese método de pago.")
    if metodo != Metodo.MANUAL and not stripe_habilitado():
        raise StripeNoDisponible("Stripe de prueba no está configurado en este entorno.")

    abierta = Liquidacion.objects.filter(organizacion=casa, estado__in=Liquidacion.ESTADOS_ABIERTOS).first()
    if abierta:
        if (abierta.deudor_id, abierta.acreedor_id, abierta.importe_centavos, abierta.metodo) == (
            deudor.pk, acreedor.pk, importe, metodo
        ):
            return abierta
        raise ValidationError("Ya hay una liquidación abierta en esta casa. Espera a que se resuelva.")

    return Liquidacion.objects.create(
        organizacion=casa, deudor=deudor, acreedor=acreedor, importe_centavos=importe, metodo=metodo,
        estado=Estado.PENDIENTE if metodo == Metodo.MANUAL else Estado.RESERVADA,
    )


def _validar_sesion(liquidacion, sesion):
    metadata = sesion.get("metadata") or {}
    if (
        liquidacion.metodo == Metodo.MANUAL
        or not (sesion.get("id") or "").startswith("cs_test_")
        or (liquidacion.sesion_stripe and liquidacion.sesion_stripe != sesion["id"])
        or sesion.get("object") != "checkout.session"
        or sesion.get("livemode") is not False
        or sesion.get("mode") != "payment"
        or sesion.get("currency") != "mxn"
        or type(sesion.get("amount_total")) is not int
        or sesion["amount_total"] != liquidacion.importe_centavos
        or sesion.get("client_reference_id") != str(liquidacion.pk)
        or sesion.get("payment_method_types") != [liquidacion.metodo]
        or any(metadata.get(campo) != valor for campo, valor in metadata_liquidacion(liquidacion).items())
    ):
        raise StripeDatosInvalidos("La sesión de Stripe no corresponde a la liquidación.")


@transaction.atomic
def vincular_sesion(liquidacion_id, casa_id, sesion):
    casa = bloquear_organizacion(casa_id)
    liquidacion = get_object_or_404(Liquidacion, pk=liquidacion_id, organizacion=casa)
    _validar_sesion(liquidacion, sesion)
    if not liquidacion.sesion_stripe:
        liquidacion.sesion_stripe = sesion["id"]
        liquidacion.save(update_fields=["sesion_stripe", "actualizada_en"])
    return liquidacion


def abrir_checkout(membresia, liquidacion_id):
    liquidacion = get_object_or_404(
        Liquidacion.objects.select_related("organizacion"),
        pk=liquidacion_id, organizacion_id=membresia.organizacion_id,
    )
    if liquidacion.deudor_id != membresia.pk:
        raise PermissionDenied
    if liquidacion.metodo == Metodo.MANUAL or liquidacion.estado != Estado.RESERVADA:
        return None

    if liquidacion.sesion_stripe:
        sesion = recuperar_sesion(liquidacion.sesion_stripe)
    elif timezone.now() + timedelta(minutes=32) < liquidacion.creada_en + VIGENCIA_CHECKOUT:
        sesion = crear_sesion(liquidacion)
    else:
        raise StripeNoDisponible(
            "La reserva sigue protegida. Si el pago no aparece, la administración debe revisar la sesión en Stripe."
        )

    vinculada = vincular_sesion(liquidacion.pk, liquidacion.organizacion_id, sesion)
    return url_checkout(sesion) if vinculada.estado == Estado.RESERVADA else None


def _estado_confirmado_por_stripe(liquidacion, sesion, tipo):
    pago = sesion.get("payment_intent")
    if pago is not None and (
        not isinstance(pago, dict)
        or not (pago.get("id") or "").startswith("pi_")
        or pago.get("livemode") is not False
        or pago.get("currency") != "mxn"
        or type(pago.get("amount")) is not int
        or pago["amount"] != liquidacion.importe_centavos
        or (liquidacion.pago_stripe and liquidacion.pago_stripe != pago["id"])
    ):
        raise StripeDatosInvalidos("El PaymentIntent no coincide con la liquidación.")
    estado_pago = pago.get("status") if pago else None
    estado_sesion = sesion.get("status")
    estado_cobro = sesion.get("payment_status")
    if estado_cobro == "paid" or estado_pago == "succeeded":
        if (
            estado_sesion == "complete" and estado_cobro == "paid" and estado_pago == "succeeded"
            and pago.get("amount_received") == liquidacion.importe_centavos
        ):
            return Estado.CONFIRMADA
        raise StripeNoDisponible("Stripe aún no devuelve un estado de pago consistente.")
    if estado_cobro != "unpaid":
        raise StripeDatosInvalidos("Estado de cobro inesperado.")
    if estado_sesion == "expired" and estado_pago in (None, "canceled", "requires_payment_method"):
        return Estado.EXPIRADA
    if estado_sesion == "complete":
        if tipo == "checkout.session.async_payment_failed":
            if liquidacion.metodo == Metodo.OXXO and estado_pago in ("requires_payment_method", "canceled"):
                return Estado.FALLIDA
            raise StripeNoDisponible("El pago todavía no tiene una falla definitiva en Stripe.")
        if tipo == "checkout.session.completed" and liquidacion.metodo == Metodo.OXXO:
            return Estado.PENDIENTE
    raise StripeNoDisponible("Stripe aún no refleja el resultado esperado de la sesión.")


def _confirmar_liquidacion(liquidacion):
    liquidacion.estado = Estado.CONFIRMADA
    liquidacion.confirmada_en = timezone.now()
    transaction.on_commit(lambda: avisar_liquidacion_confirmada(liquidacion), robust=True)


@transaction.atomic
def _aplicar_evento(liquidacion, evento, sesion):
    casa = Organizacion.objects.select_for_update().get(pk=liquidacion.organizacion_id)
    liquidacion = Liquidacion.objects.get(organizacion=casa, pk=liquidacion.pk)
    if EventoStripe.objects.filter(identificador=evento["id"]).exists():
        return
    _validar_sesion(liquidacion, sesion)
    if liquidacion.estado in Liquidacion.ESTADOS_ABIERTOS:
        if casa.estado != Organizacion.Estado.APROBADA:
            raise StripeNoDisponible("La liquidación abierta requiere una casa activa.")
        nuevo = _estado_confirmado_por_stripe(liquidacion, sesion, evento["type"])
        if nuevo == Estado.CONFIRMADA:
            _confirmar_liquidacion(liquidacion)
        else:
            liquidacion.estado = nuevo
        liquidacion.sesion_stripe = sesion["id"]
        if sesion.get("payment_intent"):
            liquidacion.pago_stripe = sesion["payment_intent"]["id"]
        liquidacion.save(update_fields=[
            "estado", "sesion_stripe", "pago_stripe", "confirmada_en", "actualizada_en"
        ])
    elif (
        liquidacion.estado in (Estado.EXPIRADA, Estado.FALLIDA)
        and sesion.get("payment_status") == "paid"
    ):
        raise StripeDatosInvalidos("Stripe devolvió un pago para una sesión que había cerrado sin cobro.")
    EventoStripe.objects.create(
        liquidacion=liquidacion, identificador=evento["id"], tipo=evento["type"]
    )


def procesar_evento(evento):
    if evento.get("type") not in EVENTOS_STRIPE:
        return
    objeto = (evento.get("data") or {}).get("object") or {}
    metadata = objeto.get("metadata") or {}
    if metadata.get("app") != APP_STRIPE:
        return
    if (
        evento.get("livemode") is not False or evento.get("account")
        or not (evento.get("id") or "").startswith("evt_")
        or not (objeto.get("id") or "").startswith("cs_test_")
    ):
        raise StripeDatosInvalidos("El evento no corresponde al modo de prueba de la cuenta.")
    try:
        liquidacion_id = UUID(metadata.get("liquidacion", ""))
    except (ValueError, TypeError, AttributeError) as error:
        raise StripeDatosInvalidos("El evento no contiene una referencia válida.") from error

    liquidacion = Liquidacion.objects.filter(pk=liquidacion_id).first()
    if not liquidacion:
        return
    _validar_sesion(liquidacion, objeto)
    if EventoStripe.objects.filter(identificador=evento["id"], liquidacion=liquidacion).exists():
        return
    sesion = recuperar_sesion(objeto["id"], con_pago=True)
    pago_evento = objeto.get("payment_intent")
    pago_evento = pago_evento.get("id") if isinstance(pago_evento, dict) else pago_evento
    pago_actual = sesion.get("payment_intent")
    if pago_evento:
        if pago_actual is None:
            raise StripeNoDisponible("Stripe aún no devuelve el PaymentIntent del evento.")
        if not isinstance(pago_actual, dict) or pago_actual.get("id") != pago_evento:
            raise StripeDatosInvalidos("La referencia del PaymentIntent del evento no coincide.")
    _aplicar_evento(liquidacion, evento, sesion)


@transaction.atomic
def resolver_ajuste(membresia, liquidacion_id, confirmar):
    casa, actor = bloquear_casa(membresia)
    liquidacion = get_object_or_404(Liquidacion, organizacion=casa, pk=liquidacion_id)
    permitidos = {liquidacion.acreedor_id}
    if not confirmar:
        permitidos.add(liquidacion.deudor_id)
    if actor.pk not in permitidos:
        raise PermissionDenied
    if liquidacion.metodo != Metodo.MANUAL or liquidacion.estado != Estado.PENDIENTE:
        raise ValidationError("El ajuste ya no está pendiente.")
    if confirmar:
        _confirmar_liquidacion(liquidacion)
    else:
        liquidacion.estado = Estado.FALLIDA
    liquidacion.save(update_fields=["estado", "confirmada_en", "actualizada_en"])
