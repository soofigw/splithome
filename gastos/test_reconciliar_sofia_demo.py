from io import StringIO
from tempfile import TemporaryDirectory
from unittest.mock import patch

from allauth.account.models import EmailAddress
from django.contrib.auth import authenticate, get_user_model
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from organizaciones.models import Invitacion, Organizacion
from organizaciones.servicios import aceptar_invitacion, emitir_invitacion

from .models import CambioEstadoGasto, EventoStripe, Gasto, Liquidacion, Reparto
from .saldos import membresias_con_saldo, proponer_liquidaciones


class PruebasReconciliarSofia(TestCase):
    plataforma = "moderadora@example.com"
    correo = "sofia-personal@example.com"

    @classmethod
    def setUpTestData(cls):
        carpeta = cls.enterClassContext(TemporaryDirectory())
        cls.enterClassContext(override_settings(ARCHIVOS_PRIVADOS_ROOT=carpeta))
        cls.usuarios = get_user_model()
        cls.usuarios.objects.create_superuser(username="moderadora", email=cls.plataforma)
        with patch.dict("os.environ", SPLITHOME_DEMO_PASSWORD="Ficticia-local-SplitHome-483!"):
            for comando in ("seed_demo", "seed_roommates_demo", "actualizar_demo_depa304"):
                call_command(comando, stdout=StringIO())
        cls.ficticia = cls.usuarios.objects.get(username="roomie-sofia")
        cls.depa = Organizacion.objects.get(slug="depa-laguna")
        cls.legado = cls.depa.membresias.get(usuario=cls.ficticia)

    def aplicar(self, **kwargs):
        salida = StringIO()
        call_command(
            "reconciliar_sofia_demo", correo_plataforma=self.plataforma, correo_sofia=self.correo,
            stdout=salida, **kwargs,
        )
        return salida.getvalue()

    def cuenta_real(self, *, verificada=True, invitada=False):
        real = self.usuarios.objects.create_user(username="personal", email=self.correo, password="Clave-personal-Demo-12")
        EmailAddress.objects.create(user=real, email=self.correo, primary=True, verified=verificada)
        if invitada:
            token = emitir_invitacion(self.depa, self.ficticia, real.email, "miembro")
            aceptar_invitacion(token, real)
        return real

    def test_cuenta_real_invitada_conserva_id_password_historial_y_saldos(self):
        real = self.cuenta_real(invitada=True)
        su_membresia = self.depa.membresias.get(usuario=real)
        fallida = Liquidacion.objects.create(
            organizacion=self.depa, acreedor=self.legado, importe_centavos=10000,
            deudor=self.depa.membresias.get(usuario__username="roomie-diego"),
            estado=Liquidacion.Estado.FALLIDA, metodo=Liquidacion.Metodo.OXXO,
            sesion_stripe="cs_test_historial_reconciliar",
        )
        EventoStripe.objects.create(
            liquidacion=fallida, identificador="evt_historial_reconciliar", tipo="checkout.session.async_payment_failed",
        )
        miembros_antes = list(membresias_con_saldo(self.depa))
        antes = {miembro.pk: miembro.saldo for miembro in miembros_antes}
        deudas_antes = {miembro.usuario.username: -miembro.saldo for miembro in miembros_antes if miembro.saldo < 0}
        self.assertEqual(set(deudas_antes), {"roomie-valeria", "roomie-diego"})
        antes[su_membresia.pk] += antes.pop(self.legado.pk)
        invitacion = Invitacion.objects.get(correo=self.correo)
        snapshots = {
            Gasto: ("autor_id", "pagador_id"), Reparto: ("participante_id",),
            CambioEstadoGasto: ("actor_id",), Liquidacion: ("acreedor_id", "deudor_id"), EventoStripe: (),
        }
        esperados = {}
        for modelo, campos in snapshots.items():
            esperados[modelo] = list(modelo.objects.order_by("pk").values())
            for fila in esperados[modelo]:
                for campo in campos:
                    if fila[campo] == self.legado.pk:
                        fila[campo] = su_membresia.pk

        self.assertIn("Cambios revertidos", self.aplicar(verificar=True))
        self.assertTrue(self.depa.membresias.filter(pk=self.legado.pk).exists())
        self.assertIn("vinculó el historial", self.aplicar())
        self.assertIn("ya administra", self.aplicar())
        self.assertEqual(self.usuarios.objects.get(pk=real.pk).password, real.password)
        self.assertTrue(EmailAddress.objects.get(email=self.correo, user=real).verified)
        self.assertEqual(Invitacion.objects.get(pk=invitacion.pk).aceptada_en, invitacion.aceptada_en)
        self.ficticia.refresh_from_db()
        self.assertFalse(self.ficticia.is_active)
        self.assertFalse(self.ficticia.has_usable_password())
        self.assertEqual(self.depa.membresias.count(), 4)
        self.assertEqual(dict(membresias_con_saldo(self.depa).values_list("pk", "saldo")), antes)
        pagos = proponer_liquidaciones(list(membresias_con_saldo(self.depa)))
        self.assertEqual({p.acreedor.pk for p in pagos}, {su_membresia.pk})
        self.assertEqual({p.deudor.usuario.username: p.importe_centavos for p in pagos}, deudas_antes)
        for modelo, filas in esperados.items():
            self.assertEqual(list(modelo.objects.order_by("pk").values()), filas)
        self.assertEqual(Gasto.objects.filter(organizacion=self.depa).count(), 37)
        self.client.force_login(real)
        self.assertEqual(self.client.get("/o/depa-laguna/categorias/").status_code, 200)
        self.assertEqual(self.client.get("/admin/").status_code, 302)
        self.assertEqual(len(mail.outbox), 0)

    def test_sin_membresia_real_traslada_uuid_original(self):
        real = self.cuenta_real()
        self.aplicar()
        self.legado.refresh_from_db()
        self.assertEqual(self.legado.usuario_id, real.pk)
        self.assertEqual(self.depa.membresias.count(), 4)

    def test_local_retirar_alias_no_verifica_correo_real_ni_cambia_id(self):
        call_command(
            "actualizar_identidades_demo", correo_plataforma=self.plataforma, correo_sofia=self.correo,
            stdout=StringIO(),
        )
        self.aplicar(adoptar_local=True)
        self.aplicar()
        self.ficticia.refresh_from_db()
        self.legado.refresh_from_db()
        self.assertEqual(self.ficticia.username, "sofia-depa304")
        self.assertEqual(self.legado.usuario_id, self.ficticia.pk)
        self.assertFalse(EmailAddress.objects.get(email=self.correo, user=self.ficticia).verified)
        self.assertFalse(EmailAddress.objects.filter(email="roomie-sofia@splithome.test").exists())
        self.assertIsNone(authenticate(email="roomie-sofia@splithome.test", password="Ficticia-local-SplitHome-483!"))
        self.assertEqual(len(mail.outbox), 0)

    def test_reparto_duplicado_aborta_sin_perder_referencias(self):
        real = self.cuenta_real(invitada=True)
        destino = self.depa.membresias.get(usuario=real)
        gasto = Reparto.objects.filter(participante=self.legado).first().gasto
        Reparto.objects.create(gasto=gasto, participante=destino, importe_centavos=1)
        with self.assertRaisesMessage(CommandError, "reparto del mismo gasto"):
            self.aplicar()
        self.assertTrue(self.depa.membresias.filter(pk=self.legado.pk).exists())
        self.assertTrue(Organizacion.objects.get(slug="casa-magnolia").membresias.filter(usuario=self.ficticia, activa=True).exists())
        self.assertTrue(Reparto.objects.filter(gasto=gasto, participante=destino).exists())

    def test_cuenta_sin_verificacion_y_checkout_abierto_bloquean_cambio(self):
        real = self.cuenta_real(verificada=False)
        with self.assertRaisesMessage(CommandError, "correo verificado"):
            self.aplicar()
        EmailAddress.objects.filter(user=real).update(verified=True)
        Liquidacion.objects.create(
            organizacion=self.depa, acreedor=self.legado, importe_centavos=10000,
            deudor=self.depa.membresias.get(usuario__username="roomie-diego"),
        )
        with self.assertRaisesMessage(CommandError, "liquidación abierta"):
            self.aplicar()
        self.assertTrue(self.depa.membresias.filter(usuario=self.ficticia).exists())

    def test_elimina_unicamente_una_cuenta_ficticia_sin_referencias(self):
        real = self.cuenta_real()
        Organizacion.objects.get(slug="casa-magnolia").membresias.filter(usuario=self.ficticia).delete()
        self.aplicar()
        self.assertFalse(self.usuarios.objects.filter(pk=self.ficticia.pk).exists())
        self.assertEqual(self.depa.membresias.get(usuario=real).pk, self.legado.pk)
