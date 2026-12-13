import hashlib
import hmac
import json
import time
from io import StringIO
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Barrier
from unittest.mock import Mock, patch

import stripe

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, connections
from django.test import Client, SimpleTestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from organizaciones.models import Membresia, Organizacion

from .liquidaciones import opciones_de_pago, procesar_evento, reservar_pago
from .models import Categoria, EventoStripe, Gasto, Liquidacion, Reparto
from .servicios import cambiar_estado, guardar_gasto
from .stripe_checkout import StripeNoDisponible, crear_sesion, metadata_liquidacion
from .tests import BaseGastos


CONFIG_STRIPE = {
    "STRIPE_SECRET_KEY": "sk_test_fixture",
    "STRIPE_WEBHOOK_SECRET": "whsec_fixture",
    "SPLITHOME_URL": "http://127.0.0.1:8131",
}


def sesion(liquidacion, *, estado="open", pago=None, pagada=False, **cambios):
    id_ = liquidacion.sesion_stripe or f"cs_test_{liquidacion.pk.hex}"
    resultado = {
        "id": id_, "object": "checkout.session", "livemode": False, "mode": "payment",
        "currency": "mxn", "amount_total": liquidacion.importe_centavos,
        "client_reference_id": str(liquidacion.pk), "metadata": metadata_liquidacion(liquidacion),
        "payment_method_types": [liquidacion.metodo],
        "status": estado, "payment_status": "paid" if pagada else "unpaid",
        "url": f"https://checkout.stripe.com/c/pay/{id_}" if estado == "open" else None,
        "payment_intent": {
            "id": f"pi_{liquidacion.pk.hex}", "livemode": False, "status": pago,
            "currency": "mxn", "amount": liquidacion.importe_centavos,
            "amount_received": liquidacion.importe_centavos if pagada else 0,
        } if pago else None,
    }
    return {**resultado, **cambios}


def evento(objeto, tipo="completed", id_="evt_pago"):
    return {
        "id": id_, "object": "event", "livemode": False, "type": f"checkout.session.{tipo}",
        "data": {"object": objeto},
    }


def firmar(cuerpo, secreto):
    tiempo = int(time.time())
    firma = hmac.new(secreto.encode(), f"{tiempo}.".encode() + cuerpo, hashlib.sha256).hexdigest()
    return f"t={tiempo},v1={firma}"


@override_settings(**CONFIG_STRIPE)
class PruebasCheckout(BaseGastos):
    def preparar_propuesta(self, importe=1700):
        gasto = self.crear_gasto(importe_centavos=importe, participantes=[(self.m_miembro.pk, None)])
        self.aprobar(gasto)
        return gasto, list(opciones_de_pago(self.casa))[0]

    def iniciar(self, opcion, metodo="card", **datos):
        return self.client.post(
            self.url("iniciar_pago"), {"propuesta": opcion.token, "metodo": metodo, **datos}
        )

    def test_checkout_solo_deudor_y_servidor_ignora_importe_enviado(self):
        _, opcion = self.preparar_propuesta()
        self.client.force_login(self.tercero)
        self.assertEqual(self.iniciar(opcion).status_code, 403)
        self.assertFalse(Liquidacion.objects.exists())
        self.client.force_login(self.miembro)
        with patch("gastos.liquidaciones.crear_sesion", side_effect=sesion) as proveedor:
            respuesta = self.iniciar(opcion, importe_centavos=1, acreedor=self.m_tercero.pk)
        liquidacion = Liquidacion.objects.get()
        self.assertEqual(respuesta.url, sesion(liquidacion)["url"])
        self.assertEqual(liquidacion.importe_centavos, 1700)
        self.assertEqual(liquidacion.deudor_id, self.m_miembro.pk)
        self.assertEqual(liquidacion.acreedor_id, self.m_admin.pk)
        self.assertEqual(liquidacion.estado, "reservada")
        self.assertEqual(proveedor.call_count, 1)

    def test_token_ajeno_devuelve_404_dentro_y_fuera_de_otra_casa(self):
        _, opcion = self.preparar_propuesta()
        self.client.force_login(self.ajeno)
        self.assertEqual(self.iniciar(opcion).status_code, 404)
        self.assertEqual(self.client.post(self.url("iniciar_pago", casa=self.otra), {
            "propuesta": opcion.token, "metodo": "card",
        }).status_code, 404)
        self.assertFalse(Liquidacion.objects.exists())

    def test_propuesta_desactualizada_y_manipulacion_de_firma(self):
        gasto, opcion = self.preparar_propuesta()
        self.client.force_login(self.miembro)
        respuesta = self.client.post(self.url("iniciar_pago"), {
            "propuesta": "X" + opcion.token, "metodo": "card",
        }, follow=True)
        self.assertContains(respuesta, "propuesta venció o no es válida")
        guardar_gasto(
            self.m_admin, gasto_id=gasto.pk, comentario="Corrección",
            **self.valores(importe_centavos=4000, participantes=[(self.m_miembro.pk, None)]),
        )
        respuesta = self.iniciar(opcion)
        self.assertRedirects(respuesta, self.url("liquidaciones"), fetch_redirect_response=False)
        self.assertContains(self.client.get(self.url("liquidaciones")), "La propuesta cambió")
        self.assertFalse(Liquidacion.objects.exists())

    def test_rechazo_de_tarjeta_reintenta_checkout_original(self):
        _, opcion = self.preparar_propuesta()
        self.client.force_login(self.miembro)
        with patch("gastos.liquidaciones.crear_sesion", side_effect=sesion):
            self.iniciar(opcion)
        liquidacion = Liquidacion.objects.get()
        original = sesion(liquidacion, pago="requires_payment_method")
        with (
            patch("gastos.liquidaciones.recuperar_sesion", return_value=original) as recuperar,
            patch("gastos.liquidaciones.crear_sesion") as nueva,
        ):
            respuesta = self.client.post(self.url("continuar_pago", liquidacion.pk))
        self.assertEqual(respuesta.url, original["url"])
        recuperar.assert_called_once_with(liquidacion.sesion_stripe)
        nueva.assert_not_called()
        self.assertEqual(self.saldos()[self.m_miembro.pk], -1700)
        liquidacion.refresh_from_db()
        self.assertEqual(liquidacion.estado, "reservada")

    def test_reserva_incierta_se_reutiliza_tras_error_de_red(self):
        _, opcion = self.preparar_propuesta()
        self.client.force_login(self.miembro)
        with patch("gastos.liquidaciones.crear_sesion", side_effect=StripeNoDisponible("Error simulado")):
            self.assertRedirects(self.iniciar(opcion), self.url("liquidaciones"))
        liquidacion = Liquidacion.objects.get()
        self.assertIsNone(liquidacion.sesion_stripe)
        self.assertEqual(liquidacion.estado, "reservada")

        with patch("gastos.liquidaciones.crear_sesion", side_effect=sesion) as proveedor:
            respuesta = self.client.post(self.url("continuar_pago", liquidacion.pk))
        self.assertEqual(respuesta.url, sesion(liquidacion)["url"])
        self.assertEqual(proveedor.call_args.args[0].pk, liquidacion.pk)
        self.assertEqual(Liquidacion.objects.count(), 1)

    def test_reserva_antigua_sin_sesion_no_se_recrea_ni_se_libera(self):
        _, opcion = self.preparar_propuesta()
        liquidacion = reservar_pago(self.m_miembro, opcion.token, "card")
        Liquidacion.objects.filter(pk=liquidacion.pk).update(creada_en=timezone.now() - timedelta(days=2))
        self.client.force_login(self.miembro)
        with patch("gastos.liquidaciones.crear_sesion") as proveedor:
            respuesta = self.client.post(self.url("continuar_pago", liquidacion.pk), follow=True)
        self.assertContains(respuesta, "reserva sigue protegida")
        proveedor.assert_not_called()
        liquidacion.refresh_from_db()
        self.assertEqual(liquidacion.estado, "reservada")

    def test_comando_recupera_sesion_validada_sin_confirmar_el_pago(self):
        _, opcion = self.preparar_propuesta()
        liquidacion = reservar_pago(self.m_miembro, opcion.token, "card")
        remota = sesion(liquidacion, estado="complete", pago="succeeded", pagada=True)
        modulo = "gastos.management.commands.recuperar_checkout.recuperar_sesion"
        with patch(modulo, return_value={**remota, "amount_total": 1}):
            with self.assertRaises(CommandError):
                call_command("recuperar_checkout", str(liquidacion.pk), remota["id"], stdout=StringIO())
        liquidacion.refresh_from_db()
        self.assertIsNone(liquidacion.sesion_stripe)
        with patch(modulo, return_value=remota):
            call_command("recuperar_checkout", str(liquidacion.pk), remota["id"], stdout=StringIO())
        liquidacion.refresh_from_db()
        self.assertEqual(liquidacion.sesion_stripe, remota["id"])
        self.assertEqual(liquidacion.estado, "reservada")
        self.assertEqual(self.saldos()[self.m_miembro.pk], -1700)

    def test_retorno_solo_muestra_estado_y_no_acepta_pago_del_navegador(self):
        _, opcion = self.preparar_propuesta()
        liquidacion = reservar_pago(self.m_miembro, opcion.token, "card")
        self.client.force_login(self.tercero)
        self.assertEqual(self.client.get(self.url("retorno_pago", liquidacion.pk)).status_code, 403)
        self.client.force_login(self.miembro)
        with patch("gastos.liquidaciones.recuperar_sesion") as proveedor:
            respuesta = self.client.get(self.url("retorno_pago", liquidacion.pk), {"payment_status": "paid"})
        proveedor.assert_not_called()
        self.assertContains(respuesta, "Reservada")
        self.assertEqual(self.saldos()[self.m_miembro.pk], -1700)

    def test_limites_de_oxxo_y_tarjeta_no_crean_sesiones_invalidas(self):
        self.client.force_login(self.miembro)
        _, opcion = self.preparar_propuesta(1_000_001)
        with patch("gastos.liquidaciones.crear_sesion") as proveedor:
            self.assertRedirects(self.iniciar(opcion, "oxxo"), self.url("liquidaciones"))
        self.assertFalse(Liquidacion.objects.exists())
        proveedor.assert_not_called()
        self.preparar_propuesta(100_000_000)
        opcion = list(opciones_de_pago(self.casa))[0]
        self.assertFalse(opcion.metodos)
        self.assertRedirects(self.iniciar(opcion), self.url("liquidaciones"))
        self.assertFalse(Liquidacion.objects.exists())

    def test_importe_menor_al_minimo_requiere_ajuste_confirmado_por_acreedor(self):
        _, opcion = self.preparar_propuesta(999)
        self.client.force_login(self.miembro)
        self.assertRedirects(self.iniciar(opcion), self.url("liquidaciones"))
        self.assertFalse(Liquidacion.objects.exists())
        self.assertRedirects(self.iniciar(opcion, "manual"), self.url("liquidaciones"))
        ajuste = Liquidacion.objects.get()
        self.assertEqual(ajuste.estado, "pendiente")
        self.assertEqual(self.saldos()[self.m_miembro.pk], -999)
        url = self.url("resolver_ajuste", ajuste.pk, "confirmar")
        self.assertEqual(self.client.post(url).status_code, 403)
        self.client.force_login(self.admin)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertRedirects(self.client.post(url), self.url("liquidaciones"))
            self.assertRedirects(self.client.post(url), self.url("liquidaciones"))
        self.assertEqual(set(self.saldos().values()), {0})
        self.assertEqual(len(mail.outbox), 1)

    @override_settings(STRIPE_SECRET_KEY="sk_live_fixture")
    def test_clave_live_nunca_abre_una_reserva(self):
        _, opcion = self.preparar_propuesta()
        self.client.force_login(self.miembro)
        with patch("gastos.liquidaciones.crear_sesion") as proveedor:
            self.assertRedirects(self.iniciar(opcion), self.url("liquidaciones"))
        proveedor.assert_not_called()
        self.assertFalse(Liquidacion.objects.exists())


@override_settings(**CONFIG_STRIPE)
class PruebasWebhook(BaseGastos):
    def preparar(self, metodo="card"):
        self.aprobar(self.crear_gasto(importe_centavos=1700, participantes=[(self.m_miembro.pk, None)]))
        opcion = list(opciones_de_pago(self.casa))[0]
        return reservar_pago(self.m_miembro, opcion.token, metodo)

    def entregar(self, datos, secreto=CONFIG_STRIPE["STRIPE_WEBHOOK_SECRET"]):
        cuerpo = json.dumps(datos, separators=(",", ":")).encode()
        return Client(enforce_csrf_checks=True).post(
            reverse("webhook_stripe"), cuerpo, content_type="application/json",
            HTTP_STRIPE_SIGNATURE=firmar(cuerpo, secreto),
        )

    def test_firma_invalida_y_cuerpo_alterado(self):
        liquidacion = self.preparar()
        datos = evento(sesion(liquidacion))
        with patch("gastos.liquidaciones.recuperar_sesion") as proveedor:
            self.assertEqual(self.entregar(datos, "whsec_otro").status_code, 400)
            cuerpo = json.dumps(datos).encode()
            respuesta = self.client.post(
                reverse("webhook_stripe"), cuerpo + b" ", content_type="application/json",
                HTTP_STRIPE_SIGNATURE=firmar(cuerpo, CONFIG_STRIPE["STRIPE_WEBHOOK_SECRET"]),
            )
            self.assertEqual(respuesta.status_code, 400)
        proveedor.assert_not_called()
        self.assertFalse(EventoStripe.objects.exists())

    def test_tarjeta_confirmada_repetida_y_correo_unico(self):
        liquidacion = self.preparar()
        remota = sesion(liquidacion, estado="complete", pago="succeeded", pagada=True)
        primero = evento(remota)
        with (
            patch("gastos.liquidaciones.recuperar_sesion", return_value=remota) as proveedor,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.assertEqual(self.entregar(primero).status_code, 200)
            self.assertEqual(self.entregar(primero).status_code, 200)
            self.assertEqual(self.entregar(evento(remota, id_="evt_segundo")).status_code, 200)
        self.assertEqual(proveedor.call_count, 2)
        liquidacion.refresh_from_db()
        self.assertEqual(liquidacion.estado, "confirmada")
        self.assertIsNotNone(liquidacion.confirmada_en)
        self.assertEqual(liquidacion.pago_stripe, remota["payment_intent"]["id"])
        self.assertEqual(set(self.saldos().values()), {0})
        self.assertEqual(EventoStripe.objects.count(), 2)
        self.assertEqual(len(mail.outbox), 1)
        self.assertCountEqual(mail.outbox[0].to, [self.miembro.email, self.admin.email])
        self.assertEqual(mail.outbox[0].alternatives[0].mimetype, "text/html")

    def test_oxxo_pendiente_luego_confirmado_evento_atrasado_no_revierte(self):
        liquidacion = self.preparar("oxxo")
        pendiente = sesion(liquidacion, estado="complete", pago="requires_action")
        with patch("gastos.liquidaciones.recuperar_sesion", return_value=pendiente):
            self.assertEqual(self.entregar(evento(pendiente, id_="evt_cupon")).status_code, 200)
        liquidacion.refresh_from_db()
        self.assertEqual(liquidacion.estado, "pendiente")
        self.assertEqual(self.saldos()[self.m_miembro.pk], -1700)
        pagada = sesion(liquidacion, estado="complete", pago="succeeded", pagada=True)
        with (
            patch("gastos.liquidaciones.recuperar_sesion", return_value=pagada),
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.assertEqual(self.entregar(evento(pagada, "async_payment_succeeded")).status_code, 200)
            self.assertEqual(self.entregar(evento(pendiente, id_="evt_atrasado")).status_code, 200)
        liquidacion.refresh_from_db()
        self.assertEqual(liquidacion.estado, "confirmada")
        self.assertEqual(set(self.saldos().values()), {0})
        self.assertEqual(len(mail.outbox), 1)

    def test_oxxo_fallido_solo_libera_con_confirmacion_actual_de_stripe(self):
        liquidacion = self.preparar("oxxo")
        pendiente = sesion(liquidacion, estado="complete", pago="processing")
        fallida = sesion(liquidacion, estado="complete", pago="requires_payment_method")
        aviso = evento(fallida, "async_payment_failed")
        with patch("gastos.liquidaciones.recuperar_sesion", return_value=pendiente):
            self.assertEqual(self.entregar(aviso).status_code, 503)
        self.assertFalse(EventoStripe.objects.exists())
        with patch("gastos.liquidaciones.recuperar_sesion", return_value=fallida):
            self.assertEqual(self.entregar(aviso).status_code, 200)
            self.assertEqual(self.entregar(evento(pendiente, id_="evt_previo")).status_code, 200)
        liquidacion.refresh_from_db()
        self.assertEqual(liquidacion.estado, "fallida")
        self.assertEqual(self.saldos()[self.m_miembro.pk], -1700)
        self.assertEqual(len(mail.outbox), 0)

    def test_sesion_expirada_libera_para_nuevo_checkout_sin_abono(self):
        liquidacion = self.preparar()
        expirada = sesion(liquidacion, estado="expired")
        with patch("gastos.liquidaciones.recuperar_sesion", return_value=expirada):
            self.assertEqual(self.entregar(evento(expirada, "expired")).status_code, 200)
        liquidacion.refresh_from_db()
        self.assertEqual(liquidacion.estado, "expirada")
        self.assertEqual(self.saldos()[self.m_miembro.pk], -1700)
        opcion = list(opciones_de_pago(self.casa))[0]
        self.assertNotEqual(reservar_pago(self.m_miembro, opcion.token, "card").pk, liquidacion.pk)

    def test_rechaza_datos_incompatibles_incluso_si_evento_esta_firmado(self):
        liquidacion = self.preparar()
        for cambios in [
            {"currency": "usd"}, {"amount_total": 1}, {"id": "cs_live_otro"},
            {"livemode": True}, {"client_reference_id": "otra"},
            {"payment_method_types": ["oxxo"]},
        ]:
            with self.subTest(cambios=cambios):
                self.assertEqual(self.entregar(evento(sesion(liquidacion, **cambios))).status_code, 400)
        remota = sesion(liquidacion, estado="complete", pagada=True, pago="succeeded")
        remota["payment_intent"]["amount"] = 100
        with patch("gastos.liquidaciones.recuperar_sesion", return_value=remota):
            self.assertEqual(self.entregar(evento(sesion(liquidacion))).status_code, 400)
        self.assertFalse(EventoStripe.objects.exists())
        self.assertEqual(self.saldos()[self.m_miembro.pk], -1700)

    def test_webhook_reintenta_si_stripe_no_responde(self):
        liquidacion = self.preparar()
        pagada = sesion(liquidacion, estado="complete", pago="succeeded", pagada=True)
        with patch("gastos.liquidaciones.recuperar_sesion", side_effect=StripeNoDisponible("Timeout")):
            self.assertEqual(self.entregar(evento(pagada)).status_code, 503)
        self.assertFalse(EventoStripe.objects.exists())
        with patch("gastos.liquidaciones.recuperar_sesion", return_value=pagada):
            self.assertEqual(self.entregar(evento(pagada)).status_code, 200)
        self.assertEqual(self.saldos()[self.m_miembro.pk], 0)

    def test_gasto_devuelto_envia_aviso_multipart_al_autor(self):
        gasto = self.crear_gasto(self.m_miembro)
        cambiar_estado(self.m_miembro, gasto.pk, "enviar", "")
        with self.captureOnCommitCallbacks(execute=True):
            cambiar_estado(self.m_admin, gasto.pk, "devolver", "Ajusta el reparto.")
        self.assertEqual(len(mail.outbox), 1)
        correo = mail.outbox[0]
        self.assertEqual(correo.to, [self.miembro.email])
        self.assertIn("Ajusta el reparto.", correo.body)
        self.assertIn("Ajusta el reparto.", correo.alternatives[0].content)


@override_settings(**CONFIG_STRIPE)
class PruebasClienteStripe(SimpleTestCase):
    def liquidacion(self, version=2):
        from types import SimpleNamespace
        from uuid import uuid4
        return SimpleNamespace(
            pk=uuid4(), organizacion_id=uuid4(), organizacion=SimpleNamespace(slug="casa"),
            metodo="oxxo", deudor_id=uuid4(), acreedor_id=uuid4(),
            creada_en=timezone.now(), importe_centavos=1999, version_checkout=version,
        )

    def test_parametros_mxn_modo_prueba_oxxo_e_idempotencia_estables(self):
        liquidacion = self.liquidacion()
        sdk = Mock()
        sdk.v1.checkout.sessions.create.return_value.to_dict.return_value = {"id": "cs_test_fixture"}
        with patch("gastos.stripe_checkout.stripe.StripeClient", return_value=sdk) as cliente:
            crear_sesion(liquidacion)
            crear_sesion(liquidacion)
        llamadas = sdk.v1.checkout.sessions.create.call_args_list
        self.assertEqual(llamadas[0], llamadas[1])
        parametros = llamadas[0].args[0]
        self.assertEqual(parametros["line_items"][0]["price_data"]["unit_amount"], 1999)
        self.assertEqual(parametros["line_items"][0]["price_data"]["currency"], "mxn")
        self.assertEqual(parametros["allowed_payment_method_types"], ["oxxo"])
        self.assertNotIn("payment_method_types", parametros)
        self.assertEqual(parametros["mode"], "payment")
        self.assertTrue(cliente.call_args.args[0].startswith("sk_test_"))
        self.assertIn(str(liquidacion.pk), llamadas[0].kwargs["options"]["idempotency_key"])


    def test_reserva_anterior_cambia_clave_solo_si_stripe_rechazo_el_parametro_retirado(self):
        liquidacion = self.liquidacion(version=1)
        retirada = stripe.InvalidRequestError(
            "The `payment_method_types` parameter is no longer supported when creating a Checkout Session.",
            "payment_method_types", http_status=400,
        )
        sdk = Mock()
        crear = sdk.v1.checkout.sessions.create
        nueva = Mock()
        nueva.to_dict.return_value = {"id": "cs_test_recuperada"}
        crear.side_effect = [retirada, nueva, retirada, nueva]
        with patch("gastos.stripe_checkout.stripe.StripeClient", return_value=sdk), self.assertLogs(
            "gastos.stripe_checkout", level="WARNING"
        ):
            self.assertEqual(crear_sesion(liquidacion), crear_sesion(liquidacion))
        original, migrada, repeticion_original, repeticion_migrada = crear.call_args_list
        self.assertEqual(original, repeticion_original)
        self.assertEqual(migrada, repeticion_migrada)
        clave = f"splithome-checkout-{liquidacion.pk}"
        self.assertEqual(original.kwargs["options"]["idempotency_key"], clave)
        self.assertEqual(migrada.kwargs["options"]["idempotency_key"], f"{clave}-v2")
        self.assertEqual(original.args[0]["payment_method_types"], ["oxxo"])
        self.assertEqual(migrada.args[0]["allowed_payment_method_types"], ["oxxo"])
        self.assertEqual(original.args[0]["expires_at"], migrada.args[0]["expires_at"])

    def test_reserva_anterior_con_sesion_exitosa_no_crea_segundo_checkout(self):
        sdk = Mock()
        crear = sdk.v1.checkout.sessions.create
        crear.return_value.to_dict.return_value = {"id": "cs_test_existente"}
        with patch("gastos.stripe_checkout.stripe.StripeClient", return_value=sdk):
            self.assertEqual(crear_sesion(self.liquidacion(version=1)), {"id": "cs_test_existente"})
        crear.assert_called_once()

    def test_error_incierto_no_cambia_clave_y_log_excluye_datos_sensibles(self):
        error = stripe.InvalidRequestError(
            "sk_test_secreto persona@example.com", "payment_method_types",
            http_status=400, headers={"request-id": "req_Prueba01", "authorization": "sk_test_secreto"},
            json_body={"privado": "persona@example.com"},
        )
        sdk = Mock()
        crear = sdk.v1.checkout.sessions.create
        crear.side_effect = error
        with patch("gastos.stripe_checkout.stripe.StripeClient", return_value=sdk), self.assertLogs(
            "gastos.stripe_checkout", level="WARNING"
        ) as registro:
            with self.assertRaises(StripeNoDisponible):
                crear_sesion(self.liquidacion(version=1))
        crear.assert_called_once()
        salida = "\n".join(registro.output)
        self.assertIn("http=400", salida)
        self.assertIn("parametro=payment_method_types", salida)
        self.assertIn("request_id=req_Prueba01", salida)
        self.assertNotIn("sk_test_secreto", salida)
        self.assertNotIn("persona@example.com", salida)


@override_settings(**CONFIG_STRIPE)
class PruebasPagosConcurrentes(TransactionTestCase):
    def setUp(self):
        casa = Organizacion.objects.create(nombre="Concurrencia", slug="concurrente", estado="aprobada")
        usuarios = get_user_model().objects
        self.acreedor = Membresia.objects.create(
            organizacion=casa, usuario=usuarios.create_user(username="acreedor", email="ac@example.test"),
            rol=Membresia.Rol.ADMINISTRADOR,
        )
        self.deudor = Membresia.objects.create(
            organizacion=casa, usuario=usuarios.create_user(username="deudor", email="de@example.test"),
            rol=Membresia.Rol.MIEMBRO,
        )
        gasto = Gasto.objects.create(
            organizacion=casa, categoria=Categoria.objects.create(organizacion=casa, nombre="Luz"),
            autor=self.acreedor, pagador=self.acreedor, importe_centavos=1700,
            descripcion="Luz", fecha=date(2026, 12, 9), modalidad="iguales", estado="aprobado",
        )
        Reparto.objects.create(gasto=gasto, participante=self.deudor, importe_centavos=1700)
        self.opcion = list(opciones_de_pago(casa))[0]

    def test_checkout_concurrente_una_reserva_y_red_fuera_de_transaccion(self):
        from .liquidaciones import abrir_checkout
        barrera = Barrier(2)
        peticiones = []

        def simular_stripe(liquidacion):
            self.assertFalse(connection.in_atomic_block)
            peticiones.append(liquidacion.pk)
            barrera.wait(timeout=5)
            return sesion(liquidacion)

        def abrir():
            try:
                reserva = reservar_pago(self.deudor, self.opcion.token, "card")
                return abrir_checkout(self.deudor, reserva.pk)
            finally:
                connections.close_all()

        with patch("gastos.liquidaciones.crear_sesion", side_effect=simular_stripe):
            with ThreadPoolExecutor(max_workers=2) as ejecutor:
                urls = list(ejecutor.map(lambda _: abrir(), range(2)))
        liquidacion = Liquidacion.objects.get()
        self.assertEqual(peticiones, [liquidacion.pk, liquidacion.pk])
        self.assertEqual(urls, [sesion(liquidacion)["url"]] * 2)

    def test_webhook_concurrente_guarda_un_evento_y_envia_un_correo(self):
        liquidacion = reservar_pago(self.deudor, self.opcion.token, "card")
        remota = sesion(liquidacion, estado="complete", pago="succeeded", pagada=True)
        aviso = evento(remota)
        barrera = Barrier(2)

        def simular_stripe(*args, **kwargs):
            self.assertFalse(connection.in_atomic_block)
            barrera.wait(timeout=5)
            return remota

        def procesar():
            try:
                procesar_evento(aviso)
            finally:
                connections.close_all()

        with patch("gastos.liquidaciones.recuperar_sesion", side_effect=simular_stripe):
            with ThreadPoolExecutor(max_workers=2) as ejecutor:
                list(ejecutor.map(lambda _: procesar(), range(2)))
        self.assertEqual(EventoStripe.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        liquidacion.refresh_from_db()
        self.assertEqual(liquidacion.estado, "confirmada")
