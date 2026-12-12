from datetime import timedelta
from urllib.parse import urlsplit

import stripe
from django.conf import settings
from django.urls import reverse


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


def crear_sesion(liquidacion):
    base = settings.SPLITHOME_URL + reverse(
        "gastos:retorno_pago", args=[liquidacion.organizacion.slug, liquidacion.pk]
    )
    meta = metadata_liquidacion(liquidacion)
    parametros = {
        "mode": "payment",
        "adaptive_pricing": {"enabled": False},
        "payment_method_types": [liquidacion.metodo],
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
    try:
        return cliente_stripe().v1.checkout.sessions.create(
            parametros, options={"idempotency_key": f"splithome-checkout-{liquidacion.pk}"}
        ).to_dict()
    except stripe.StripeError as error:
        raise StripeNoDisponible(
            "No se pudo confirmar la sesión con Stripe. Reintenta el mismo pago o revisa su estado."
        ) from error


def recuperar_sesion(sesion_id, *, con_pago=False):
    try:
        parametros = {"expand": ["payment_intent"]} if con_pago else {}
        sesion = cliente_stripe().v1.checkout.sessions.retrieve(sesion_id, parametros).to_dict()
    except stripe.StripeError as error:
        raise StripeNoDisponible("Stripe no respondió. La reserva se conserva.") from error
    if sesion.get("id") != sesion_id:
        raise StripeDatosInvalidos("La sesión devuelta por Stripe no coincide.")
    return sesion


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
