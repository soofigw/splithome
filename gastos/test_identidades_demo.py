from io import StringIO
from tempfile import TemporaryDirectory
from unittest.mock import patch

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.urls import reverse

from organizaciones.models import Invitacion, Membresia, Organizacion
from organizaciones.servicios import aceptar_invitacion, emitir_invitacion

from .models import CambioEstadoGasto, Gasto, Liquidacion, Reparto
from .saldos import membresias_con_saldo


class PruebasIdentidadesDemo(TestCase):
    correo_plataforma = "admin-personal@example.com"
    correo_sofia = "sofia-personal@example.com"

    @classmethod
    def setUpTestData(cls):
        carpeta = cls.enterClassContext(TemporaryDirectory())
        cls.enterClassContext(override_settings(ARCHIVOS_PRIVADOS_ROOT=carpeta))
        with patch.dict("os.environ", SPLITHOME_DEMO_PASSWORD="Ficticia-local-SplitHome-483!"):
            for comando in ("seed_demo", "seed_roommates_demo", "actualizar_demo_depa304"):
                call_command(comando, stdout=StringIO())
        cls.plataforma = get_user_model().objects.create_superuser(
            username="admin-personal", email=cls.correo_plataforma,
        )
        cls.sofia = get_user_model().objects.get(username="roomie-sofia")
        cls.magnolia = Organizacion.objects.get(slug="casa-magnolia")
        cls.depa = Organizacion.objects.get(slug="depa-laguna")

    def aplicar(self, **kwargs):
        salida = StringIO()
        call_command(
            "actualizar_identidades_demo", correo_plataforma=self.correo_plataforma,
            correo_sofia=self.correo_sofia, stdout=salida, **kwargs,
        )
        return salida.getvalue()

    def test_conserva_relaciones_verificacion_y_saldos(self):
        modelos = (Gasto, Reparto, CambioEstadoGasto, Liquidacion, Invitacion)
        datos_antes = {modelo: list(modelo.objects.order_by("pk").values()) for modelo in modelos}
        membresias = list(Membresia.objects.order_by("pk").values())
        usuarios = dict(get_user_model().objects.values_list("pk", "password"))
        saldos = dict(membresias_con_saldo(self.depa).values_list("pk", "saldo"))
        direccion = EmailAddress.objects.get(email="roomie-valeria@splithome.test")
        self.assertIn("Salidas de Magnolia: 2", self.aplicar())
        self.assertIn("Salidas de Magnolia: 0", self.aplicar())

        for modelo in modelos:
            self.assertEqual(datos_antes[modelo], list(modelo.objects.order_by("pk").values()))
        for fila in membresias:
            if fila["organizacion_id"] == self.magnolia.pk and fila["usuario_id"] in (
                self.sofia.pk, get_user_model().objects.get(username="demo-admin").pk,
            ):
                fila["activa"] = False
        self.assertEqual(membresias, list(Membresia.objects.order_by("pk").values()))
        self.assertEqual(usuarios, dict(get_user_model().objects.values_list("pk", "password")))
        self.assertEqual(saldos, dict(membresias_con_saldo(self.depa).values_list("pk", "saldo")))
        direccion.refresh_from_db()
        self.assertEqual(direccion.email, "valeriamtz@gmail.test")
        self.assertTrue(direccion.primary and direccion.verified)
        self.assertTrue(EmailAddress.objects.get(email="roomie-sofia@splithome.test").verified)
        self.assertFalse(EmailAddress.objects.get(email=self.correo_sofia, primary=True).verified)
        self.assertFalse(EmailAddress.objects.get(email=self.correo_plataforma, primary=True).verified)
        self.assertTrue(self.plataforma.has_perm("organizaciones.aprobar_organizacion"))
        self.assertTrue(self.plataforma.has_perm("cuentas.change_usuariopersonalizado"))
        self.assertFalse(self.plataforma.membresias.exists())
        self.client.force_login(self.plataforma)
        self.assertEqual(self.client.get(reverse("admin:cuentas_usuariopersonalizado_changelist")).status_code, 200)
        self.sofia.refresh_from_db()
        self.client.force_login(self.sofia)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)
        self.assertEqual(self.client.get("/o/casa-magnolia/").status_code, 404)
        self.assertEqual(self.client.get("/o/depa-laguna/invitar/").status_code, 200)
        self.client.logout()
        respuesta = self.client.post(reverse("account_login"), {
            "login": "roomie-sofia@splithome.test", "password": "Ficticia-local-SplitHome-483!",
        })
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.sofia.pk)
        self.assertEqual(len(mail.outbox), 0)

    def test_conflicto_con_cuenta_real_que_acepto_invitacion_no_mueve_datos(self):
        cuenta = get_user_model().objects.create_user(username="invitada-real", email=self.correo_sofia)
        EmailAddress.objects.create(user=cuenta, email=cuenta.email, verified=True, primary=True)
        token = emitir_invitacion(self.depa, self.sofia, cuenta.email, Membresia.Rol.MIEMBRO)
        aceptar_invitacion(token, cuenta)
        invitaciones = list(Invitacion.objects.values())
        with self.assertRaisesMessage(CommandError, "Conflicto de correo"):
            self.aplicar()
        self.assertEqual(invitaciones, list(Invitacion.objects.values()))
        self.assertTrue(self.depa.membresias.filter(usuario=cuenta, activa=True).exists())
        self.assertTrue(self.magnolia.membresias.filter(usuario=self.sofia, activa=True).exists())
        self.assertFalse(EmailAddress.objects.filter(email=self.correo_plataforma).exists())

    def test_repeticion_conserva_invitacion_a_magnolia_y_correo_ya_verificado(self):
        self.aplicar()
        direccion = EmailAddress.objects.get(email=self.correo_sofia)
        direccion.verified = True
        direccion.save(update_fields=["verified"])
        camila = get_user_model().objects.get(username="roomie-camila")
        aceptar_invitacion(emitir_invitacion(self.magnolia, camila, direccion.email, Membresia.Rol.MIEMBRO), self.sofia)
        self.aplicar()
        direccion.refresh_from_db()
        self.assertTrue(direccion.verified)
        self.assertTrue(self.magnolia.membresias.filter(usuario=self.sofia, activa=True).exists())
        self.client.force_login(self.sofia)
        self.assertEqual(self.client.get("/o/casa-magnolia/").status_code, 200)
        self.assertEqual(self.client.get("/o/casa-magnolia/categorias/").status_code, 403)

    def test_retiene_membresia_con_saldo_y_revierte_la_actualizacion(self):
        Liquidacion.objects.create(
            organizacion=self.magnolia, deudor=self.magnolia.membresias.get(usuario=self.sofia),
            acreedor=self.magnolia.membresias.get(usuario__username="roomie-camila"),
            importe_centavos=3000, estado=Liquidacion.Estado.CONFIRMADA,
        )
        with self.assertRaisesMessage(CommandError, "Liquida tu saldo"):
            self.aplicar()
        self.sofia.refresh_from_db()
        self.assertEqual(self.sofia.email, "roomie-sofia@splithome.test")
        self.assertTrue(self.magnolia.membresias.filter(usuario=self.sofia, activa=True).exists())

    def test_verificacion_reversa_y_no_otorga_permisos_a_un_correo_sin_verificar(self):
        self.assertIn("Cambios revertidos", self.aplicar(verificar=True))
        self.assertTrue(self.magnolia.membresias.filter(usuario=self.sofia, activa=True).exists())
        self.assertFalse(EmailAddress.objects.filter(email=self.correo_sofia).exists())
        get_user_model().objects.filter(pk=self.plataforma.pk).update(is_superuser=False, is_staff=False)
        with self.assertRaisesMessage(CommandError, "Verifica primero"):
            self.aplicar()
        EmailAddress.objects.create(user=self.plataforma, email=self.correo_plataforma, primary=True, verified=True)
        self.aplicar()
        administrador = get_user_model().objects.get(pk=self.plataforma.pk)
        self.assertTrue(administrador.is_staff)
        self.assertFalse(administrador.is_superuser)
        self.assertTrue(administrador.has_perm("organizaciones.aprobar_organizacion"))
        self.assertTrue(administrador.has_perm("cuentas.change_usuariopersonalizado"))
