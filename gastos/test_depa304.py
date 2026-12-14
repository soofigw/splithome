from io import StringIO
from tempfile import TemporaryDirectory
from unittest.mock import patch

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

from organizaciones.models import Invitacion, Membresia, Organizacion
from organizaciones.servicios import aceptar_invitacion, emitir_invitacion

from .demo_depa304 import CONSUMOS_DEPA304
from .liquidaciones import opciones_de_pago, reservar_pago
from .models import EventoStripe, Gasto, Liquidacion
from .saldos import membresias_con_saldo
from .servicios import salir_de_casa


class PruebasDepa304(TestCase):
    @classmethod
    def setUpTestData(cls):
        carpeta = cls.enterClassContext(TemporaryDirectory())
        cls.enterClassContext(override_settings(ARCHIVOS_PRIVADOS_ROOT=carpeta))
        with patch.dict("os.environ", SPLITHOME_DEMO_PASSWORD="Ficticia-local-SplitHome-483!"):
            for comando in ("seed_demo", "seed_roommates_demo"):
                call_command(comando, stdout=StringIO())
        cls.depa = Organizacion.objects.get(slug="depa-laguna")
        cls.magnolia = Organizacion.objects.get(slug="casa-magnolia")

    def aplicar(self):
        salida = StringIO()
        call_command("actualizar_demo_depa304", stdout=salida)
        return salida.getvalue()

    def miembro(self, persona):
        return self.depa.membresias.get(usuario__username=f"roomie-{persona}")

    def test_preserva_una_invitacion_aceptada_y_el_historial_original(self):
        cuenta = get_user_model().objects.create_user(username="invitada", email="invitada@example.test")
        EmailAddress.objects.create(user=cuenta, email=cuenta.email, primary=True, verified=True)
        token = emitir_invitacion(self.depa, self.miembro("sofia").usuario, cuenta.email, "miembro")
        aceptar_invitacion(token, cuenta)
        otra = Organizacion.objects.get(slug="demo-tarjeta")
        Liquidacion.objects.create(
            organizacion=otra, deudor=otra.membresias.get(usuario__username="demo-tarjeta"),
            acreedor=otra.membresias.get(usuario__username="demo-admin"), importe_centavos=15000,
            estado="confirmada", sesion_stripe="cs_test_conservar",
        )
        antes = list(Gasto.objects.order_by("pk").values())
        invitaciones = list(Invitacion.objects.order_by("pk").values())
        membresias = list(Membresia.objects.order_by("pk").values())
        pagos = list(Liquidacion.objects.order_by("pk").values())
        usuarios = dict(get_user_model().objects.values_list("pk", "password"))
        self.assertIn("18 gastos", self.aplicar())

        casa = Organizacion.objects.get(pk=self.depa.pk)
        self.assertEqual((casa.nombre, casa.slug), ("Depa 304", "depa-laguna"))
        self.assertEqual(antes, list(Gasto.objects.filter(pk__in=[fila["id"] for fila in antes]).order_by("pk").values()))
        self.assertEqual(invitaciones, list(Invitacion.objects.order_by("pk").values()))
        self.assertEqual(membresias, list(Membresia.objects.filter(
            pk__in=[fila["id"] for fila in membresias]
        ).order_by("pk").values()))
        self.assertEqual(pagos, list(Liquidacion.objects.order_by("pk").values()))
        self.assertEqual(usuarios, dict(get_user_model().objects.values_list("pk", "password")))
        self.assertEqual(self.miembro("sofia").usuario.get_full_name(), "Sofía Gutiérrez")
        self.assertTrue(self.magnolia.membresias.filter(usuario=self.miembro("sofia").usuario, rol="miembro").exists())
        self.assertEqual(len(mail.outbox), 0)
        self.assertFalse(EventoStripe.objects.exists())

    def test_repeticion_conserva_ediciones_y_permisos_manuales(self):
        sofia = self.miembro("sofia").usuario
        personal = Membresia.objects.create(organizacion=self.magnolia, usuario=sofia, rol="administrador")
        self.aplicar()
        gasto = Gasto.objects.get(organizacion=self.depa, descripcion="Taquetes para la repisa del pasillo")
        Gasto.objects.filter(pk=gasto.pk).update(descripcion="Taquetes y dos arandelas para la repisa")
        antes = Gasto.objects.count()
        self.assertIn("ya existen", self.aplicar())
        self.assertEqual(antes, Gasto.objects.count())
        gasto.refresh_from_db()
        personal.refresh_from_db()
        self.assertEqual(gasto.descripcion, "Taquetes y dos arandelas para la repisa")
        self.assertEqual(personal.rol, "administrador")
        self.assertTrue(gasto.miniatura.storage.exists(gasto.miniatura.name))

    @patch("gastos.liquidaciones.stripe_habilitado", return_value=True)
    def test_deudas_independientes_misma_casa_y_andrea_puede_salir(self, stripe_disponible):
        self.aplicar()
        saldos = {m.usuario.username: m.saldo for m in membresias_con_saldo(self.depa)}
        self.assertEqual(sum(saldos.values()), 0)
        self.assertEqual(saldos["roomie-andrea"], 0)
        self.assertGreater(saldos["roomie-sofia"], 0)
        self.assertEqual(set(Gasto.objects.filter(organizacion=self.depa).values_list("estado", flat=True)),
                         set(Gasto.Estado.values))
        self.assertFalse(Gasto.objects.filter(organizacion=self.depa, fecha__gt=timezone.localdate()).exists())
        self.assertGreater(Gasto.objects.filter(organizacion=self.depa, fecha__month=12).count(), 12)
        self.assertEqual(Gasto.objects.filter(organizacion=self.depa).count(), 19 + len(CONSUMOS_DEPA304))
        with self.assertRaisesMessage(ValidationError, "Liquida tu saldo"):
            salir_de_casa(self.miembro("valeria"))
        andrea = self.miembro("andrea")
        salir_de_casa(andrea)
        andrea.refresh_from_db()
        self.assertFalse(andrea.activa)

        pagos = {opcion.pago.deudor.usuario.username: opcion for opcion in opciones_de_pago(self.depa)}
        self.assertEqual(set(pagos), {"roomie-valeria", "roomie-diego"})
        self.assertTrue(all(opcion.pago.acreedor.pk == self.miembro("sofia").pk for opcion in pagos.values()))
        tarjeta = reservar_pago(self.miembro("valeria"), pagos["roomie-valeria"].token, "card")
        with self.assertRaisesMessage(ValidationError, "Ya hay una liquidación abierta"):
            reservar_pago(self.miembro("diego"), pagos["roomie-diego"].token, "oxxo")
        # Estado simulado de la prueba. Esta operación vive únicamente en test_postgres.
        Liquidacion.objects.filter(pk=tarjeta.pk).update(estado="confirmada")
        pendiente, = opciones_de_pago(self.depa)
        oxxo = reservar_pago(self.miembro("diego"), pendiente.token, "oxxo")
        self.assertEqual(oxxo.organizacion_id, tarjeta.organizacion_id)
        self.assertEqual(oxxo.metodo, "oxxo")

    def test_una_operacion_abierta_impide_reescribir_el_escenario(self):
        Liquidacion.objects.create(
            organizacion=self.depa, deudor=self.miembro("valeria"), acreedor=self.miembro("sofia"),
            importe_centavos=12000, estado="pendiente",
        )
        antes = Gasto.objects.count()
        with self.assertRaisesMessage(CommandError, "liquidación abierta"):
            self.aplicar()
        self.depa.refresh_from_db()
        self.assertEqual(self.depa.nombre, "Depa Laguna")
        self.assertEqual(Gasto.objects.count(), antes)
