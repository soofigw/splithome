from datetime import date
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.urls import reverse

from organizaciones.models import Membresia, Organizacion

from .management.commands.seed_roommates_demo import CUENTA_REVISORA, correo_roommate
from .models import Categoria, CambioEstadoGasto, EventoStripe, Gasto, Liquidacion, Reparto
from .saldos import membresias_con_saldo, proponer_liquidaciones
from .servicios import acciones_disponibles


class PruebasSeedRoommates(TestCase):
    def setUp(self):
        carpeta = self.enterContext(TemporaryDirectory())
        self.ruta = Path(carpeta)
        self.enterContext(self.settings(ARCHIVOS_PRIVADOS_ROOT=carpeta))
        self.password = "Ficticia-para-prueba-roomies-924!"

    def ejecutar(self, comando="seed_roommates_demo", password=None):
        salida = StringIO()
        with patch.dict("os.environ", SPLITHOME_DEMO_PASSWORD=self.password if password is None else password):
            call_command(comando, stdout=salida)
        return salida.getvalue()

    def test_carga_dos_casas_meses_importes_repartos_y_historico_sin_stripe(self):
        self.ejecutar("seed_demo")
        self.assertIn("37 gastos", self.ejecutar())
        laguna = Organizacion.objects.get(slug="depa-laguna", estado="aprobada")
        magnolia = Organizacion.objects.get(slug="casa-magnolia", estado="aprobada")
        self.assertEqual(EmailAddress.objects.filter(email__startswith="roomie-", verified=True).count(), 7)
        for casa, admin in [(laguna, "Sofía"), (magnolia, "Camila")]:
            gastos = Gasto.objects.filter(organizacion=casa)
            self.assertEqual({f.month for f in gastos.values_list("fecha", flat=True)}, {10, 11, 12})
            self.assertEqual(set(gastos.values_list("estado", flat=True)), set(Gasto.Estado.values))
            self.assertEqual(casa.membresias.get(rol="administrador").usuario.first_name, admin)
            self.assertTrue(proponer_liquidaciones(list(membresias_con_saldo(casa))))
            self.assertEqual(sum(m.saldo for m in membresias_con_saldo(casa)), 0)
            for gasto in gastos:
                self.assertTrue(gasto.ticket.storage.exists(gasto.ticket.name))
                self.assertTrue(gasto.miniatura.storage.exists(gasto.miniatura.name))
                anterior = ""
                for cambio in gasto.historial.select_related("actor").order_by("fecha"):
                    self.assertEqual(cambio.anterior, anterior)
                    self.assertEqual(cambio.actor.organizacion_id, casa.pk)
                    self.assertEqual(cambio.fecha.date(), gasto.fecha)
                    if anterior:
                        gasto.estado = anterior
                        disponibles = {clave for clave, _, _ in acciones_disponibles(gasto, cambio.actor)}
                        acciones = {
                            "revision": "enviar", "aprobado": "aprobar", "devuelto": "devolver", "anulado": "anular",
                        }
                        self.assertIn(acciones[cambio.nuevo], disponibles)
                    anterior = cambio.nuevo
                gasto.refresh_from_db()
                self.assertEqual(gasto.estado, anterior)

        requeridos = {
            "Renta": 800000, "Electricidad CFE": 86000, "Gas LP": 65000, "Internet": 55000,
            "Agua": 17000, "Supermercado": 245000, "Pizza del viernes": 68000, "Productos de limpieza": 30000,
        }
        diciembre = Gasto.objects.filter(organizacion=laguna, fecha__month=12, estado="aprobado")
        self.assertEqual(dict(diciembre.values_list("descripcion", "importe_centavos")), requeridos)
        self.assertEqual(set(diciembre.values_list("modalidad", flat=True)), set(Gasto.Modalidad.values))
        self.assertEqual(diciembre.order_by().values("pagador").distinct().count(), 3)
        renta = Gasto.objects.get(organizacion=magnolia, descripcion="Renta", fecha=date(2026, 12, 1))
        self.assertEqual(renta.importe_centavos, 1200000)
        self.assertEqual(
            dict(renta.repartos.values_list("participante__usuario__first_name", "puntos_porcentuales")),
            {"Camila": 4500, "Daniel": 3000, "Mariana": 2500},
        )
        for casa, persona in [(laguna, "andrea"), (magnolia, "mariana")]:
            self.assertEqual(membresias_con_saldo(casa).get(usuario__email=correo_roommate(persona)).saldo, 0)
        self.assertTrue(magnolia.membresias.filter(usuario__email=CUENTA_REVISORA, rol="miembro").exists())
        self.assertFalse(laguna.membresias.filter(usuario__email=CUENTA_REVISORA).exists())
        historial = Liquidacion.objects.get(organizacion=laguna)
        self.assertEqual(historial.estado, "fallida")
        self.assertEqual(historial.metodo, "manual")
        self.assertEqual(historial.importe_centavos, 850)
        self.assertIsNone(historial.confirmada_en)
        self.assertIsNone(historial.sesion_stripe)
        self.assertFalse(EventoStripe.objects.exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_repeticion_preserva_ediciones_y_seed_original_incluyendo_pago(self):
        self.ejecutar("seed_demo")
        tarjeta = Organizacion.objects.get(slug="demo-tarjeta")
        oxxo = Organizacion.objects.get(slug="demo-oxxo")
        cobro = Liquidacion.objects.create(
            organizacion=tarjeta, deudor=tarjeta.membresias.get(usuario__username="demo-tarjeta"),
            acreedor=tarjeta.membresias.get(usuario__username="demo-admin"), importe_centavos=15000,
            estado="confirmada", sesion_stripe="cs_test_fixture_existente",
        )
        modelos = (Organizacion, Membresia, Categoria, Gasto, Reparto, CambioEstadoGasto, Liquidacion)
        cuentas_previas = list(get_user_model().objects.order_by("pk").values())
        ids_previos = {modelo: set(modelo.objects.values_list("pk", flat=True)) for modelo in modelos}
        anteriores = {
            modelo: list(modelo.objects.filter(pk__in=ids_previos[modelo]).order_by("pk").values())
            for modelo in modelos
        }

        self.ejecutar()
        for modelo in modelos:
            self.assertEqual(
                anteriores[modelo], list(modelo.objects.filter(pk__in=ids_previos[modelo]).order_by("pk").values())
            )
        self.assertEqual(
            cuentas_previas, list(get_user_model().objects.filter(pk__in=[c["id"] for c in cuentas_previas])
                                 .order_by("pk").values())
        )
        casa = Organizacion.objects.get(slug="depa-laguna")
        Gasto.objects.filter(organizacion=casa, descripcion="Pizza del viernes").update(descripcion="Pizza corregida")
        pizza = Gasto.objects.get(organizacion=casa, descripcion="Pizza corregida")
        miembros = casa.membresias.filter(usuario__email=correo_roommate("andrea"))
        miembros.update(activa=False)
        counts = [modelo.objects.count() for modelo in modelos]
        archivos = sorted(p.relative_to(self.ruta) for p in self.ruta.rglob("*.jpg"))
        self.assertIn("ya existen", self.ejecutar(password=""))
        self.assertEqual(counts, [modelo.objects.count() for modelo in modelos])
        self.assertEqual(archivos, sorted(p.relative_to(self.ruta) for p in self.ruta.rglob("*.jpg")))
        self.assertTrue(Gasto.objects.filter(pk=pizza.pk, descripcion="Pizza corregida").exists())
        self.assertFalse(miembros.get().activa)
        self.assertTrue(Liquidacion.objects.filter(pk=cobro.pk, estado="confirmada").exists())
        self.assertEqual(Gasto.objects.filter(organizacion=oxxo).count(), 2)

    def test_tickets_privados_y_acceso_de_revision(self):
        self.ejecutar("seed_demo")
        self.ejecutar()
        magnolia = Organizacion.objects.get(slug="casa-magnolia")
        gasto = Gasto.objects.filter(organizacion=magnolia).first()
        url = reverse("gastos:miniatura", args=[magnolia.slug, gasto.pk])
        revisor = get_user_model().objects.get(email=CUENTA_REVISORA)
        self.client.force_login(revisor)
        respuesta = self.client.get(url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(b"".join(respuesta.streaming_content).startswith(b"\xff\xd8"))

        sofia = get_user_model().objects.get(email=correo_roommate("sofia"))
        self.client.force_login(sofia)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_colision_y_password_invalido_no_crean_datos_parciales(self):
        self.ejecutar("seed_demo")
        with self.assertRaisesMessage(CommandError, "al menos 12"):
            self.ejecutar(password="corta")
        with self.assertRaisesMessage(CommandError, "colisión"):
            Organizacion.objects.create(slug="casa-magnolia", nombre="Casa preexistente")
            self.ejecutar()
        self.assertFalse(Organizacion.objects.filter(slug="depa-laguna").exists())
        self.assertFalse(get_user_model().objects.filter(email__startswith="roomie-").exists())
