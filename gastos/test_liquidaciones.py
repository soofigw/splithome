import hashlib
import hmac
import json
import time
from io import StringIO
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Barrier, Event
from unittest.mock import Mock, patch

import stripe

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, connections
from django.test import Client, SimpleTestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from organizaciones.models import Membresia, Organizacion

from .liquidaciones import cerrar_checkout, opciones_de_pago, procesar_evento, reservar_pago
from .models import Categoria, EventoStripe, Gasto, Liquidacion, Reparto
from .saldos import membresias_con_saldo
from .servicios import cambiar_estado, guardar_gasto
from .stripe_checkout import StripeNoDisponible, crear_sesion, expirar_sesion, metadata_liquidacion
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
            **self.valores(importe_centavos=1400, participantes=[(self.m_miembro.pk, None)]),
        )
        respuesta = self.iniciar(opcion)
        self.assertRedirects(respuesta, self.url("liquidaciones"), fetch_redirect_response=False)
        self.assertContains(self.client.get(self.url("liquidaciones")), "La propuesta cambió")
        self.assertFalse(Liquidacion.objects.exists())

    def test_importes_y_presupuesto_de_consultas_con_varias_reservas(self):
        self.aprobar(self.crear_gasto(importe_centavos=399550, participantes=[(self.m_miembro.pk, None)]))
        abierta = {
            "organizacion": self.casa, "deudor": self.m_miembro, "acreedor": self.m_admin,
            "importe_centavos": 4500, "metodo": "oxxo", "estado": "pendiente",
        }
        Liquidacion.objects.create(**abierta)
        Liquidacion.objects.create(**abierta)
        self.client.force_login(self.miembro)
        with self.assertNumQueries(7):
            pantalla = self.client.get(self.url("liquidaciones"))
        self.assertContains(pantalla, "Deuda vigente")
        self.assertContains(pantalla, "$3,995.50")
        self.assertContains(pantalla, "$90.00")
        self.assertContains(pantalla, "$3,905.50")
        self.assertContains(pantalla, "Consultar estado en Stripe", count=2)
        self.assertContains(pantalla, 'name="metodo" value="card"')
        self.assertEqual(self.saldos()[self.m_miembro.pk], -399550)

    def test_reenvio_de_solicitud_expirada_no_crea_un_cobro_nuevo(self):
        _, opcion = self.preparar_propuesta()
        pago = reservar_pago(self.m_miembro, opcion.token, "card", "12.00")
        expirado = sesion(pago, estado="expired")
        with patch("gastos.liquidaciones.recuperar_sesion", return_value=expirado):
            procesar_evento(evento(expirado, "expired"))
        self.assertEqual(reservar_pago(self.m_miembro, opcion.token, "card", "12.00").pk, pago.pk)
        with self.assertRaisesMessage(ValidationError, "Esta solicitud ya se usó"):
            reservar_pago(self.m_miembro, opcion.token, "oxxo", "12.00")
        self.assertEqual(Liquidacion.objects.count(), 1)
        nuevo, = opciones_de_pago(self.casa)
        self.assertNotEqual(reservar_pago(self.m_miembro, nuevo.token, "card", "12.00").pk, pago.pk)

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

    def test_abono_parcial_con_webhook_repetido_y_pago_completo_del_restante(self):
        _, opcion = self.preparar_propuesta(3901)
        self.client.force_login(self.miembro)
        pantalla = self.client.get(self.url("liquidaciones"))
        self.assertContains(pantalla, "Deuda vigente")
        self.assertContains(pantalla, "39.01")
        self.assertContains(pantalla, "25 %")
        with patch("gastos.liquidaciones.crear_sesion", side_effect=sesion):
            self.iniciar(opcion, importe="12,34")
        abono = Liquidacion.objects.get()
        self.assertEqual(abono.importe_centavos, 1234)
        self.assertEqual(self.saldos()[self.m_miembro.pk], -3901)
        remota = sesion(abono, estado="complete", pagada=True, pago="succeeded")
        with (
            patch("gastos.liquidaciones.recuperar_sesion", return_value=remota),
            self.captureOnCommitCallbacks(execute=True),
        ):
            procesar_evento(evento(remota))
            procesar_evento(evento(remota))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(EventoStripe.objects.count(), 1)
        self.assertEqual(self.saldos()[self.m_miembro.pk], -2667)
        self.assertEqual(self.saldos()[self.m_admin.pk], 2667)
        with patch("gastos.liquidaciones.crear_sesion", side_effect=sesion) as crear:
            self.iniciar(opcion, importe="12.34")
            crear.assert_not_called()
            vigente = list(opciones_de_pago(self.casa))[0]
            self.assertEqual(vigente.pago.importe_centavos, 2667)
            self.iniciar(vigente, importe="26.67")
        restante = Liquidacion.objects.exclude(pk=abono.pk).get()
        remota = sesion(restante, estado="complete", pagada=True, pago="succeeded")
        with patch("gastos.liquidaciones.recuperar_sesion", return_value=remota):
            procesar_evento(evento(remota, id_="evt_restante"))
        self.assertEqual(set(self.saldos().values()), {0})

    def test_importe_personalizado_rechaza_invalidos_y_aplica_limites_al_abono(self):
        _, opcion = self.preparar_propuesta(100_000_000)
        self.client.force_login(self.miembro)
        with patch("gastos.liquidaciones.crear_sesion", side_effect=sesion) as crear:
            for importe, metodo in (
                ("", "card"), ("0", "card"), ("-10", "card"), ("10.001", "card"),
                ("1e3", "card"), ("NaN", "card"), ("1000000.01", "oxxo"),
                ("9.99", "card"), ("9.99", "oxxo"), ("10000.01", "oxxo"),
                ("1000000", "card"), ("12.00", "manual"), ("10.00", "otro"),
            ):
                with self.subTest(importe=importe, metodo=metodo):
                    self.assertRedirects(self.iniciar(opcion, metodo, importe=importe), self.url("liquidaciones"))
            crear.assert_not_called()
            self.assertFalse(Liquidacion.objects.exists())
            self.iniciar(opcion, "oxxo", importe="10000.00")
        self.assertEqual(Liquidacion.objects.get().importe_centavos, 1_000_000)

    def test_abono_no_puede_superar_propuesta_y_minimo_inclusivo(self):
        _, opcion = self.preparar_propuesta()
        self.client.force_login(self.miembro)
        with patch("gastos.liquidaciones.crear_sesion", side_effect=sesion) as crear:
            self.assertRedirects(self.iniciar(opcion, importe="17.01"), self.url("liquidaciones"))
            crear.assert_not_called()
            self.iniciar(opcion, "oxxo", importe="10.00")
        self.assertEqual(Liquidacion.objects.get().importe_centavos, 1000)


@override_settings(**CONFIG_STRIPE)
class PruebasCerrarCheckout(BaseGastos):
    def preparar(self, metodo="card", *, vinculada=True):
        gasto = self.crear_gasto(importe_centavos=8000, participantes=[(self.m_miembro.pk, None)])
        self.aprobar(gasto)
        opcion = list(opciones_de_pago(self.casa))[0]
        liquidacion = reservar_pago(self.m_miembro, opcion.token, metodo)
        if vinculada:
            liquidacion.sesion_stripe = sesion(liquidacion)["id"]
            liquidacion.save(update_fields=["sesion_stripe"])
        self.client.force_login(self.miembro)
        return liquidacion

    def test_cancelacion_verifica_expiracion_y_conserva_historial_y_deuda(self):
        pago = self.preparar()
        expirada = sesion(pago, estado="expired", pago="canceled")
        url = self.url("cerrar_checkout", pago.pk, "cancelar")
        with (
            patch("gastos.liquidaciones.recuperar_sesion", side_effect=[sesion(pago), expirada]),
            patch("gastos.liquidaciones.expirar_sesion", return_value=expirada) as expirar,
        ):
            respuesta = self.client.post(url, follow=True)
            self.assertContains(respuesta, "Cancelada")
            procesar_evento(evento(expirada, "expired"))
            procesar_evento(evento(expirada, "expired"))
        expirar.assert_called_once_with(pago.sesion_stripe)
        pago.refresh_from_db()
        self.assertEqual(pago.estado, Liquidacion.Estado.CANCELADA)
        self.assertEqual(self.saldos()[self.m_miembro.pk], -8000)
        self.assertEqual(EventoStripe.objects.count(), 1)

    def test_cambia_en_ambas_direcciones_con_reserva_e_id_distintos(self):
        pago = self.preparar()
        for metodo, importe in (("oxxo", 4000), ("card", 6000)):
            with self.subTest(metodo=metodo):
                with (
                    patch("gastos.liquidaciones.recuperar_sesion", return_value=sesion(pago)),
                    patch("gastos.liquidaciones.expirar_sesion", return_value=sesion(pago, estado="expired")),
                    patch("gastos.liquidaciones.crear_sesion", side_effect=sesion) as crear,
                ):
                    url = self.url("cerrar_checkout", pago.pk, "cambiar")
                    datos = {"importe": str(importe // 100), "metodo": metodo}
                    respuesta = self.client.post(url, datos)
                    self.client.post(url, datos)
                nueva = Liquidacion.objects.get(estado=Liquidacion.Estado.RESERVADA)
                self.assertNotEqual(nueva.pk, pago.pk)
                self.assertNotEqual(nueva.sesion_stripe, pago.sesion_stripe)
                self.assertEqual((nueva.importe_centavos, nueva.metodo), (importe, metodo))
                self.assertEqual(respuesta.url, sesion(nueva)["url"])
                crear.assert_called_once()
                pago.refresh_from_db()
                self.assertEqual(pago.estado, Liquidacion.Estado.CANCELADA)
                pago = nueva
        self.assertEqual(Liquidacion.objects.count(), 3)

    def test_cambio_invalido_no_cierra_checkout_vigente(self):
        pago = self.preparar()
        with patch("gastos.liquidaciones.recuperar_sesion") as consulta:
            respuesta = self.client.post(self.url("cerrar_checkout", pago.pk, "cambiar"), {
                "importe": "80.01", "metodo": "oxxo",
            }, follow=True)
        self.assertContains(respuesta, "no superar la propuesta vigente")
        consulta.assert_not_called()
        pago.refresh_from_db()
        self.assertEqual(pago.estado, Liquidacion.Estado.RESERVADA)

    def test_cupon_oxxo_sin_webhook_aun_impide_cancelar_o_cambiar(self):
        pago = self.preparar("oxxo")
        remota = sesion(pago, estado="complete", pago="requires_action")
        with (
            patch("gastos.liquidaciones.recuperar_sesion", return_value=remota),
            patch("gastos.liquidaciones.expirar_sesion") as expirar,
            patch("gastos.liquidaciones.crear_sesion") as crear,
        ):
            for accion in ("cancelar", "cambiar"):
                respuesta = self.client.post(self.url("cerrar_checkout", pago.pk, accion), {
                    "importe": "20", "metodo": "card",
                }, follow=True)
                self.assertContains(respuesta, "referencia OXXO pendiente")
        expirar.assert_not_called()
        crear.assert_not_called()
        pago.refresh_from_db()
        self.assertEqual(pago.estado, Liquidacion.Estado.PENDIENTE)
        self.assertEqual(self.saldos()[self.m_miembro.pk], -8000)

    def test_pago_remoto_ya_confirmado_se_reconcilia_y_no_se_puede_cancelar(self):
        pago = self.preparar()
        remota = sesion(pago, estado="complete", pago="succeeded", pagada=True)
        url = self.url("cerrar_checkout", pago.pk, "cancelar")
        with (
            patch("gastos.liquidaciones.recuperar_sesion", return_value=remota) as consulta,
            patch("gastos.liquidaciones.expirar_sesion") as expirar,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.assertContains(self.client.post(url, follow=True), "Stripe ya confirmó el pago")
            self.assertContains(self.client.post(url, follow=True), "ya no admite cambios ni cancelación")
            consulta.assert_called_once()
            procesar_evento(evento(remota))
        expirar.assert_not_called()
        pago.refresh_from_db()
        self.assertEqual(pago.estado, Liquidacion.Estado.CONFIRMADA)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(set(self.saldos().values()), {0})

    def test_timeout_o_expiracion_no_confirmada_no_liberan_ni_crean_reemplazo(self):
        pago = self.preparar()
        url = self.url("cerrar_checkout", pago.pk, "cambiar")
        datos = {"importe": "20", "metodo": "oxxo"}
        for operacion in ("recuperar_sesion", "expirar_sesion"):
            with self.subTest(operacion=operacion):
                with (
                    patch("gastos.liquidaciones.recuperar_sesion", return_value=sesion(pago)),
                    patch(f"gastos.liquidaciones.{operacion}", side_effect=StripeNoDisponible("Reserva protegida")),
                    patch("gastos.liquidaciones.crear_sesion") as crear,
                ):
                    self.assertContains(self.client.post(url, datos, follow=True), "Reserva protegida")
                crear.assert_not_called()
        with (
            patch("gastos.liquidaciones.recuperar_sesion", return_value=sesion(pago)),
            patch("gastos.liquidaciones.expirar_sesion", return_value=sesion(pago)),
        ):
            self.assertContains(self.client.post(url, datos, follow=True), "resultado esperado")
        self.assertEqual(Liquidacion.objects.count(), 1)
        pago.refresh_from_db()
        self.assertEqual(pago.estado, Liquidacion.Estado.RESERVADA)

    def test_checkout_heredado_con_sesion_vinculada_no_se_recrea(self):
        pago = self.preparar()
        Liquidacion.objects.filter(pk=pago.pk).update(
            version_checkout=1, creada_en=timezone.now() - timedelta(days=2)
        )
        with (
            patch("gastos.liquidaciones.recuperar_sesion", return_value=sesion(pago, estado="expired")),
            patch("gastos.liquidaciones.crear_sesion") as crear,
            patch("gastos.liquidaciones.expirar_sesion") as expirar,
        ):
            self.client.post(self.url("cerrar_checkout", pago.pk, "cancelar"))
        crear.assert_not_called()
        expirar.assert_not_called()
        pago.refresh_from_db()
        self.assertEqual(pago.estado, Liquidacion.Estado.EXPIRADA)
        self.assertEqual(pago.version_checkout, 1)

    def test_reserva_antigua_sin_id_no_se_libera(self):
        pago = self.preparar(vinculada=False)
        Liquidacion.objects.filter(pk=pago.pk).update(creada_en=timezone.now() - timedelta(days=2))
        with patch("gastos.liquidaciones.crear_sesion") as crear:
            respuesta = self.client.post(self.url("cerrar_checkout", pago.pk, "cancelar"), follow=True)
        crear.assert_not_called()
        self.assertContains(respuesta, "reserva sigue protegida")
        pago.refresh_from_db()
        self.assertEqual(pago.estado, Liquidacion.Estado.RESERVADA)
        self.assertIsNone(pago.sesion_stripe)

    def test_cerrar_requiere_post_csrf_y_pagador_de_la_casa(self):
        pago = self.preparar()
        with patch("gastos.liquidaciones.recuperar_sesion") as consulta:
            for accion in ("cancelar", "cambiar"):
                url = self.url("cerrar_checkout", pago.pk, accion)
                self.client.force_login(self.miembro)
                self.assertEqual(self.client.get(url).status_code, 405)
                estricto = Client(enforce_csrf_checks=True)
                estricto.force_login(self.miembro)
                self.assertEqual(estricto.post(url).status_code, 403)
                for usuario, esperado in ((self.admin, 403), (self.tercero, 403), (self.ajeno, 404)):
                    self.client.force_login(usuario)
                    self.assertEqual(self.client.post(url).status_code, esperado)
                self.client.logout()
                self.assertEqual(self.client.post(url).status_code, 302)
        consulta.assert_not_called()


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
        inconsistente = sesion(liquidacion, estado="complete", pago="requires_payment_method")
        inconsistente["payment_intent"]["amount_received"] = 100
        with patch("gastos.liquidaciones.recuperar_sesion", return_value=inconsistente):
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

    def test_expirar_reconsulta_si_checkout_gano_la_carrera(self):
        sdk = Mock()
        api = sdk.v1.checkout.sessions
        api.expire.side_effect = stripe.InvalidRequestError("Sesión completa", None, http_status=400)
        id_sesion = "cs_test_carrera"
        actual = {"id": id_sesion, "status": "complete", "payment_status": "paid"}
        api.retrieve.return_value.to_dict.return_value = actual
        with patch("gastos.stripe_checkout.stripe.StripeClient", return_value=sdk):
            self.assertEqual(expirar_sesion(id_sesion), actual)
        api.expire.assert_called_once_with(id_sesion, options={
            "idempotency_key": f"splithome-expire-{id_sesion}",
        })
        api.retrieve.assert_called_once_with(id_sesion, {"expand": ["payment_intent"]})

    def test_timeout_de_expiracion_conserva_la_incertidumbre(self):
        sdk = Mock()
        api = sdk.v1.checkout.sessions
        api.expire.side_effect = stripe.APIConnectionError("Timeout")
        with patch("gastos.stripe_checkout.stripe.StripeClient", return_value=sdk):
            with self.assertRaises(StripeNoDisponible):
                expirar_sesion("cs_test_carrera")
        api.retrieve.assert_not_called()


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
        self.gasto = Gasto.objects.create(
            organizacion=casa, categoria=Categoria.objects.create(organizacion=casa, nombre="Luz"),
            autor=self.acreedor, pagador=self.acreedor, importe_centavos=1700,
            descripcion="Luz", fecha=date(2026, 12, 9), modalidad="iguales", estado="aprobado",
        )
        Reparto.objects.create(gasto=self.gasto, participante=self.deudor, importe_centavos=1700)
        self.casa = casa
        self.opcion = list(opciones_de_pago(casa))[0]

    def competir(self, *solicitudes):
        barrera = Barrier(len(solicitudes))

        def reservar(solicitud):
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    backend, = cursor.fetchone()
                barrera.wait(timeout=5)
                try:
                    pago = reservar_pago(*solicitud)
                except ValidationError as error:
                    return backend, error.messages[0]
                return backend, pago.pk
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(solicitudes)) as ejecutor:
            resultados = list(ejecutor.map(reservar, solicitudes))
        self.assertEqual(len({backend for backend, _ in resultados}), len(solicitudes))
        self.assertEqual(sum(m.saldo for m in membresias_con_saldo(self.casa)), 0)
        return [resultado for _, resultado in resultados]

    def test_abonos_compatibles_del_mismo_importe_tienen_reservas_distintas(self):
        self.gasto.importe_centavos = 2500
        self.gasto.save(update_fields=["importe_centavos"])
        self.gasto.repartos.update(importe_centavos=2500)
        primera, = opciones_de_pago(self.casa)
        otra, = opciones_de_pago(self.casa)
        resultados = self.competir(
            (self.deudor, primera.token, "card", "12.00"),
            (self.deudor, otra.token, "card", "12.00"),
        )
        ids = set(Liquidacion.objects.values_list("pk", flat=True))
        self.assertEqual(set(resultados), ids)
        self.assertEqual(len(ids), 2)
        self.assertEqual(sum(Liquidacion.objects.values_list("importe_centavos", flat=True)), 2400)
        residual, = opciones_de_pago(self.casa)
        self.assertEqual((residual.pago.importe_centavos, residual.metodos), (100, (Liquidacion.Metodo.MANUAL,)))

    def test_dos_solicitudes_simultaneas_no_superan_la_deuda_disponible(self):
        otra, = opciones_de_pago(self.casa)
        resultados = self.competir(
            (self.deudor, self.opcion.token, "card", "12.00"),
            (self.deudor, otra.token, "card", "12.00"),
        )
        pago = Liquidacion.objects.get()
        self.assertIn(pago.pk, resultados)
        self.assertIn("La propuesta cambió. El importe supera el saldo disponible para este pago.", resultados)

    def test_dos_deudores_compiten_por_el_mismo_saldo_disponible(self):
        deudor_extra = self.casa.membresias.create(usuario=get_user_model().objects.create_user("extra"))
        otro_acreedor = self.casa.membresias.create(usuario=get_user_model().objects.create_user("otro-acreedor"))
        self.gasto.pk = None
        self.gasto.importe_centavos = 1700
        self.gasto.save()
        Reparto.objects.create(gasto=self.gasto, participante=deudor_extra, importe_centavos=1700)
        antes = {o.pago.deudor.pk: o.token for o in opciones_de_pago(self.casa)}
        # Entre la emisión de los dos formularios y el envío, una corrección
        # redistribuye parte del crédito a otro acreedor.
        self.gasto.pagador = otro_acreedor
        self.gasto.importe_centavos = 1400
        self.gasto.save(update_fields=["pagador", "importe_centavos"])
        self.gasto.repartos.update(importe_centavos=1400)
        ajustes = Gasto.objects.create(
            organizacion=self.casa, categoria=self.gasto.categoria, autor=self.acreedor,
            pagador=self.acreedor, importe_centavos=300, descripcion="Agua", fecha=self.gasto.fecha,
            modalidad="iguales", estado="aprobado",
        )
        Reparto.objects.create(gasto=ajustes, participante=deudor_extra, importe_centavos=300)
        resultados = self.competir(
            (self.deudor, antes[self.deudor.pk], "card", "15.00"),
            (deudor_extra, antes[deudor_extra.pk], "card", "15.00"),
        )
        pago = Liquidacion.objects.get()
        self.assertEqual(pago.acreedor_id, self.acreedor.pk)
        self.assertIn(pago.pk, resultados)
        self.assertIn("La propuesta cambió. El importe supera el saldo disponible para este pago.", resultados)

    def test_oxxo_pendiente_y_tarjeta_acumulan_solo_cuando_se_confirman(self):
        # Aumenta la deuda para que ambos abonos superen el mínimo de Stripe.
        self.gasto.importe_centavos = 399550
        self.gasto.save(update_fields=["importe_centavos"])
        self.gasto.repartos.update(importe_centavos=399550)
        opcion, = opciones_de_pago(self.casa)
        oxxo = reservar_pago(self.deudor, opcion.token, "oxxo", "90.00")
        pendiente = sesion(oxxo, estado="complete", pago="requires_action")
        with patch("gastos.liquidaciones.recuperar_sesion", return_value=pendiente):
            procesar_evento(evento(pendiente, id_="evt_referencia"))
        siguiente, = opciones_de_pago(self.casa)
        self.assertEqual(siguiente.pago.importe_centavos, 390550)
        tarjeta_id, oxxo_id = self.competir(
            (self.deudor, siguiente.token, "card", "30.00"),
            (self.deudor, opcion.token, "oxxo", "90.00"),
        )
        self.assertEqual(oxxo_id, oxxo.pk)
        self.assertNotEqual(tarjeta_id, oxxo_id)
        self.assertEqual(membresias_con_saldo(self.casa).get(pk=self.deudor.pk).saldo, -399550)
        tarjeta = Liquidacion.objects.get(pk=tarjeta_id)
        pagada = sesion(tarjeta, estado="complete", pago="succeeded", pagada=True)
        with patch("gastos.liquidaciones.recuperar_sesion", return_value=pagada):
            aviso = evento(pagada, id_="evt_tarjeta")
            procesar_evento(aviso)
            procesar_evento(aviso)
        self.assertEqual(membresias_con_saldo(self.casa).get(pk=self.deudor.pk).saldo, -396550)
        oxxo.refresh_from_db()
        self.assertEqual(oxxo.estado, Liquidacion.Estado.PENDIENTE)
        self.assertEqual(EventoStripe.objects.count(), 2)
        self.assertEqual(sum(m.saldo for m in membresias_con_saldo(self.casa)), 0)

    def test_expiracion_concurrente_libera_solo_la_reserva_anterior_si_el_reemplazo_no_cabe(self):
        self.gasto.importe_centavos = 2500
        self.gasto.save(update_fields=["importe_centavos"])
        self.gasto.repartos.update(importe_centavos=2500)
        opcion, = opciones_de_pago(self.casa)
        anterior = reservar_pago(self.deudor, opcion.token, "card", "10.00")
        abierta = sesion(anterior)
        anterior.sesion_stripe = abierta["id"]
        anterior.save(update_fields=["sesion_stripe"])
        otro_abono, = opciones_de_pago(self.casa)
        expirar_iniciado, abono_reservado = Event(), Event()
        expirada = sesion(anterior, estado="expired")

        def expirar(*args):
            self.assertFalse(connection.in_atomic_block)
            expirar_iniciado.set()
            self.assertTrue(abono_reservado.wait(timeout=5))
            return expirada

        def cambiar():
            try:
                return cerrar_checkout(self.deudor, anterior.pk, cambio=("20.00", "oxxo"))
            finally:
                connections.close_all()

        with (
            patch("gastos.liquidaciones.recuperar_sesion", return_value=abierta),
            patch("gastos.liquidaciones.expirar_sesion", side_effect=expirar),
            ThreadPoolExecutor(max_workers=1) as ejecutor,
        ):
            resultado = ejecutor.submit(cambiar)
            try:
                self.assertTrue(expirar_iniciado.wait(timeout=5))
                nuevo = reservar_pago(self.deudor, otro_abono.token, "card", "14.00")
            finally:
                abono_reservado.set()
            cerrada, reemplazo = resultado.result(timeout=10)
        self.assertIsNone(reemplazo)
        self.assertEqual(cerrada.estado, Liquidacion.Estado.CANCELADA)
        self.assertEqual(Liquidacion.objects.filter(estado__in=Liquidacion.ESTADOS_ABIERTOS).get().pk, nuevo.pk)
        restante, = opciones_de_pago(self.casa)
        self.assertEqual(restante.pago.importe_centavos, 1100)

    def test_dos_reemplazos_simultaneos_de_la_misma_reserva_solo_crean_un_abono(self):
        original = reservar_pago(self.deudor, self.opcion.token, "card")
        abierta = sesion(original)
        original.sesion_stripe = abierta["id"]
        original.save(update_fields=["sesion_stripe"])
        expirada = sesion(original, estado="expired")
        barrera = Barrier(2)

        def expirar(sesion_id):
            self.assertEqual(sesion_id, abierta["id"])
            self.assertFalse(connection.in_atomic_block)
            barrera.wait(timeout=5)
            return expirada

        def cambiar():
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    backend, = cursor.fetchone()
                anterior, nueva = cerrar_checkout(self.deudor, original.pk, cambio=("12.00", "oxxo"))
                return backend, anterior, nueva
            finally:
                connections.close_all()

        with (
            patch("gastos.liquidaciones.recuperar_sesion", return_value=abierta),
            patch("gastos.liquidaciones.expirar_sesion", side_effect=expirar),
            ThreadPoolExecutor(max_workers=2) as ejecutor,
        ):
            solicitudes = [ejecutor.submit(cambiar) for _ in range(2)]
            resultados = [solicitud.result(timeout=10) for solicitud in solicitudes]

        self.assertEqual(len({backend for backend, _, _ in resultados}), 2)
        self.assertEqual({anterior.estado for _, anterior, _ in resultados}, {Liquidacion.Estado.CANCELADA})
        reemplazo, = [nueva for _, _, nueva in resultados if nueva]
        self.assertEqual(Liquidacion.objects.count(), 2)
        self.assertEqual(Liquidacion.objects.get(estado=Liquidacion.Estado.RESERVADA).pk, reemplazo.pk)
        self.assertEqual((reemplazo.metodo, reemplazo.importe_centavos), (Liquidacion.Metodo.OXXO, 1200))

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

    def test_cambio_concurrente_con_webhook_de_cobro_no_abre_un_segundo_checkout(self):
        self.verificar_cierre_concurrente_con_confirmacion(cambio=("12.00", "oxxo"))

    def test_cancelacion_concurrente_con_confirmacion_conserva_el_cobro(self):
        self.verificar_cierre_concurrente_con_confirmacion(cambio=None)

    def verificar_cierre_concurrente_con_confirmacion(self, *, cambio):
        liquidacion = reservar_pago(self.deudor, self.opcion.token, "card")
        abierta = sesion(liquidacion)
        liquidacion.sesion_stripe = abierta["id"]
        liquidacion.save(update_fields=["sesion_stripe"])
        pagada = sesion(liquidacion, estado="complete", pago="succeeded", pagada=True)
        expirar_iniciado = Event()
        webhook_finalizado = Event()

        def simular_stripe(*args, **kwargs):
            self.assertFalse(connection.in_atomic_block)
            return pagada if expirar_iniciado.is_set() else abierta

        def intentar_expirar(*args):
            self.assertFalse(connection.in_atomic_block)
            expirar_iniciado.set()
            self.assertTrue(webhook_finalizado.wait(timeout=5))
            return pagada

        def cambiar():
            try:
                return cerrar_checkout(self.deudor, liquidacion.pk, cambio=cambio)
            finally:
                connections.close_all()

        def confirmar():
            try:
                self.assertTrue(expirar_iniciado.wait(timeout=5))
                procesar_evento(evento(pagada))
                procesar_evento(evento(pagada))
            finally:
                webhook_finalizado.set()
                connections.close_all()

        with (
            patch("gastos.liquidaciones.recuperar_sesion", side_effect=simular_stripe),
            patch("gastos.liquidaciones.expirar_sesion", side_effect=intentar_expirar),
            ThreadPoolExecutor(max_workers=2) as ejecutor,
        ):
            cierre = ejecutor.submit(cambiar)
            webhook = ejecutor.submit(confirmar)
            anterior, nueva = cierre.result(timeout=10)
            webhook.result(timeout=10)
        self.assertIsNone(nueva)
        self.assertEqual(anterior.estado, Liquidacion.Estado.CONFIRMADA)
        self.assertEqual(Liquidacion.objects.count(), 1)
        self.assertEqual(EventoStripe.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)
