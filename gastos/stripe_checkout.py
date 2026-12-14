import logging
import re
from datetime import timedelta
from urllib.parse import urlsplit

import stripe
from django.conf import settings
from django.urls import reverse


logger = logging.getLogger(__name__)
APP_STRIPE = "splithome"
EVENTOS_STRIPE = {
    "checkout.session.completed",
    "checkout.session.async_payment_succeeded",
    "checkout.session.async_payment_failed",
    "checkout.session.expired",
}
VIGENCIA_CHECKOUT = timedelta(hours=2)


class StripeNoDisponible(Exception):
    pass


class StripeDatosInvalidos(Exception):
    pass


def stripe_habilitado():
    return (
        settings.STRIPE_SECRET_KEY.startswith(("sk_test_", "rk_test_"))
        and settings.STRIPE_WEBHOOK_SECRET.startswith("whsec_")
    )


def cliente_stripe():
    if not stripe_habilitado():
        raise StripeNoDisponible("Configura las claves de prueba de Stripe y el secreto del webhook.")
    return stripe.StripeClient(
        settings.STRIPE_SECRET_KEY,
        http_client=stripe.RequestsClient(timeout=8),
        max_network_retries=0,
    )


def metadata_liquidacion(liquidacion):
    return {
        "app": APP_STRIPE,
        "liquidacion": str(liquidacion.pk),
        "casa": str(liquidacion.organizacion_id),
        "deudor": str(liquidacion.deudor_id),
        "acreedor": str(liquidacion.acreedor_id),
    }


def _registrar_error_stripe(operacion, error):
    # Solo campos diagnósticos. El mensaje, el cuerpo y las cabeceras pueden contener secretos.
    parametro = (getattr(error, "param", None) or "").split("[", 1)[0]
    campos = {
        "adaptive_pricing", "allowed_payment_method_types", "cancel_url", "client_reference_id",
        "expand", "expires_at", "line_items", "metadata", "mode", "payment_intent_data",
        "payment_method_options", "payment_method_types", "success_url",
    }
    codigo = error.code
    codigos = {
        "amount_too_large", "amount_too_small", "api_key_expired", "idempotency_key_in_use",
        "parameter_invalid_empty", "parameter_invalid_integer", "parameter_invalid_string_blank",
        "parameter_missing", "parameter_unknown", "payment_method_unactivated",
        "rate_limit", "resource_missing", "url_invalid",
    }
    solicitud = error.request_id or ""
    logger.warning(
        "Stripe %s: tipo=%s http=%s codigo=%s parametro=%s request_id=%s",
        operacion, type(error).__name__, error.http_status if type(error.http_status) is int else "-",
        codigo if codigo in codigos else "-", parametro if parametro in campos else "-",
        solicitud if re.fullmatch(r"req_[A-Za-z0-9]{1,64}", solicitud) else "-",
    )


def crear_sesion(liquidacion):
    base = settings.SPLITHOME_URL + reverse(
        "gastos:retorno_pago", args=[liquidacion.organizacion.slug, liquidacion.pk]
    )
    meta = metadata_liquidacion(liquidacion)
    parametros = {
        "mode": "payment",
        "adaptive_pricing": {"enabled": False},
        "allowed_payment_method_types": [liquidacion.metodo],
        "success_url": base,
        "cancel_url": base,
        "expires_at": int((liquidacion.creada_en + VIGENCIA_CHECKOUT).timestamp()),
        "client_reference_id": str(liquidacion.pk),
        "metadata": meta,
        "payment_intent_data": {"metadata": meta},
        "line_items": [{
            "quantity": 1,
            "price_data": {
                "currency": "mxn",
                "unit_amount": liquidacion.importe_centavos,
                "product_data": {"name": "Liquidación de prueba · SplitHome"},
            },
        }],
    }
    if liquidacion.metodo == "oxxo":
        parametros["payment_method_options"] = {"oxxo": {"expires_after_days": 1}}
    api = cliente_stripe().v1.checkout.sessions
    clave = f"splithome-checkout-{liquidacion.pk}"
    try:
        if liquidacion.version_checkout == 1:
            # Reproducir exactamente la solicitud original. Solo un rechazo explícito
            # del parámetro autoriza usar una segunda clave para esta reserva.
            anterior = parametros.copy()
            anterior["payment_method_types"] = anterior.pop("allowed_payment_method_types")
            try:
                return api.create(anterior, options={"idempotency_key": clave}).to_dict()
            except stripe.InvalidRequestError as error:
                if not (
                    error.http_status == 400
                    and error.param == "payment_method_types"
                    and (error.user_message or "").startswith(
                        "The `payment_method_types` parameter is no longer supported when creating a Checkout Session."
                    )
                ):
                    raise
                _registrar_error_stripe("migrar Checkout anterior", error)

        return api.create(parametros, options={"idempotency_key": f"{clave}-v2"}).to_dict()
    except stripe.StripeError as error:
        _registrar_error_stripe("crear Checkout", error)
        raise StripeNoDisponible(
            "No se pudo confirmar la sesión con Stripe. Reintenta el mismo pago o revisa su estado."
        ) from error


def recuperar_sesion(sesion_id, *, con_pago=False):
    try:
        parametros = {"expand": ["payment_intent"]} if con_pago else {}
        sesion = cliente_stripe().v1.checkout.sessions.retrieve(sesion_id, parametros).to_dict()
    except stripe.StripeError as error:
        _registrar_error_stripe("consultar Checkout", error)
        raise StripeNoDisponible("Stripe no respondió. La reserva se conserva.") from error
    if sesion.get("id") != sesion_id:
        raise StripeDatosInvalidos("La sesión devuelta por Stripe no coincide.")
    return sesion


def expirar_sesion(sesion_id):
    try:
        cliente_stripe().v1.checkout.sessions.expire(
            sesion_id, options={"idempotency_key": f"splithome-expire-{sesion_id}"}
        )
    except stripe.InvalidRequestError as error:
        # Stripe also rejects this request if the customer completed Checkout first.
        _registrar_error_stripe("expirar Checkout", error)
    except stripe.StripeError as error:
        _registrar_error_stripe("expirar Checkout", error)
        raise StripeNoDisponible("No se pudo verificar la cancelación. La reserva se conserva.") from error
    return recuperar_sesion(sesion_id, con_pago=True)


def verificar_evento(cuerpo, firma):
    if not stripe_habilitado():
        raise StripeNoDisponible("Webhook de Stripe sin configurar.")
    try:
        return stripe.Webhook.construct_event(
            cuerpo, firma, settings.STRIPE_WEBHOOK_SECRET
        ).to_dict()
    except (stripe.SignatureVerificationError, ValueError) as error:
        raise StripeDatosInvalidos("Firma o contenido del evento inválidos.") from error


def url_checkout(sesion):
    if sesion.get("status") != "open":
        return None
    url = sesion.get("url") or ""
    destino = urlsplit(url)
    if destino.scheme != "https" or destino.netloc != "checkout.stripe.com":
        raise StripeDatosInvalidos("La URL de Checkout no coincide con Stripe.")
    return url
