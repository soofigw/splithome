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

from organizaciones.models import Membresia, Organizacion

from .management.commands.seed_demo import correo_demo
from .models import Categoria, CambioEstadoGasto, EventoStripe, Gasto, Liquidacion, Reparto
from .saldos import membresias_con_saldo, proponer_liquidaciones
from .servicios import salir_de_casa


class PruebasSeedDemo(TestCase):
    def setUp(self):
        carpeta = self.enterContext(TemporaryDirectory())
        self.archivos = Path(carpeta)
        self.enterContext(self.settings(ARCHIVOS_PRIVADOS_ROOT=carpeta))

    def sembrar(self, password="Password-ficticio-SeedTest-85!"):
        salida = StringIO()
        with patch.dict("os.environ", SPLITHOME_DEMO_PASSWORD=password):
            call_command("seed_demo", stdout=salida)
        return salida.getvalue()

    def test_crea_cuentas_roles_estados_repartos_tickets_y_dos_pagos_independientes(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.assertIn("5 cuentas", self.sembrar())
        self.assertEqual(get_user_model().objects.count(), 5)
        self.assertEqual(EmailAddress.objects.filter(primary=True, verified=True).count(), 5)
        plataforma = get_user_model().objects.get(email=correo_demo("plataforma"))
        self.assertTrue(plataforma.is_staff)
        self.assertFalse(plataforma.is_superuser)
        self.assertTrue(plataforma.has_perm("organizaciones.aprobar_organizacion"))

        tarjeta = Organizacion.objects.get(slug="demo-tarjeta", estado="aprobada")
        oxxo = Organizacion.objects.get(slug="demo-oxxo", estado="aprobada")
        self.assertEqual(Categoria.objects.count(), 12)
        self.assertEqual(tarjeta.membresias.get(usuario__email=correo_demo("admin")).rol, "administrador")
        self.assertEqual(oxxo.membresias.get(usuario__email=correo_demo("admin")).rol, "miembro")
        self.assertEqual(set(Gasto.objects.values_list("estado", flat=True)), set(Gasto.Estado.values))
        self.assertEqual(set(Gasto.objects.values_list("modalidad", flat=True)), set(Gasto.Modalidad.values))
        self.assertEqual(len({gasto.fecha.month for gasto in Gasto.objects.all()}), 3)
        self.assertEqual(Gasto.objects.count(), 7)
        for casa, cuenta, importe in [(tarjeta, "tarjeta", 15000), (oxxo, "oxxo", 12000)]:
            saldos = list(membresias_con_saldo(casa))
            self.assertEqual(sum(miembro.saldo for miembro in saldos), 0)
            pago, = proponer_liquidaciones(saldos)
            self.assertEqual(pago.importe_centavos, importe)
            self.assertEqual(pago.deudor.usuario.email, correo_demo(cuenta))

        saldo_cero = tarjeta.membresias.get(usuario__email=correo_demo("saldo-cero"))
        salir_de_casa(saldo_cero)
        saldo_cero.refresh_from_db()
        self.assertFalse(saldo_cero.activa)
        for gasto in Gasto.objects.all():
            self.assertTrue(gasto.ticket.storage.exists(gasto.ticket.name))
            self.assertTrue(gasto.miniatura.storage.exists(gasto.miniatura.name))
        self.assertEqual(len(mail.outbox), 0)
        self.assertFalse(Liquidacion.objects.exists())
        self.assertFalse(EventoStripe.objects.exists())

    def test_repetir_con_otros_valores_no_duplica_ni_restaura_datos(self):
        anterior = get_user_model().objects.create_user(username="existente", email="otro@example.test")
        self.sembrar()
        tarjeta = Organizacion.objects.get(slug="demo-tarjeta")
        gasto = Gasto.objects.filter(organizacion=tarjeta).first()
        Gasto.objects.filter(pk=gasto.pk).update(descripcion="Editado durante la grabación")
        retiro = tarjeta.membresias.get(usuario__email=correo_demo("saldo-cero"))
        salir_de_casa(retiro)
        usuario = get_user_model().objects.get(email=correo_demo("tarjeta"))
        hash_anterior = usuario.password
        modelos = (get_user_model(), EmailAddress, Organizacion, Membresia, Categoria, Gasto, Reparto, CambioEstadoGasto)
        conteos = [modelo.objects.count() for modelo in modelos]
        archivos = sorted(ruta.relative_to(self.archivos) for ruta in self.archivos.rglob("*.jpg"))
        self.assertIn("ya existe", self.sembrar(password=""))
        self.assertEqual(conteos, [modelo.objects.count() for modelo in modelos])
        self.assertEqual(archivos, sorted(ruta.relative_to(self.archivos) for ruta in self.archivos.rglob("*.jpg")))
        usuario.refresh_from_db()
        anterior.refresh_from_db()
        gasto.refresh_from_db()
        retiro.refresh_from_db()
        self.assertEqual(usuario.password, hash_anterior)
        self.assertEqual(anterior.email, "otro@example.test")
        self.assertEqual(gasto.descripcion, "Editado durante la grabación")
        self.assertFalse(retiro.activa)

    def test_colision_con_correo_ajeno_no_eleva_usuario_ni_siembra_parcialmente(self):
        existente = get_user_model().objects.create_user(
            username="persona-existente", email=correo_demo("plataforma").upper(),
        )
        with self.assertRaisesMessage(CommandError, "Ya existe una cuenta"):
            self.sembrar()
        existente.refresh_from_db()
        self.assertFalse(existente.is_staff)
        self.assertEqual(get_user_model().objects.count(), 1)
        self.assertFalse(Organizacion.objects.exists())
        self.assertFalse(Gasto.objects.exists())

    def test_colision_con_slug_ajeno_conserva_casa(self):
        existente = Organizacion.objects.create(nombre="Proyecto previo", slug="demo-tarjeta")
        with self.assertRaisesMessage(CommandError, "Ya existe una casa"):
            self.sembrar()
        existente.refresh_from_db()
        self.assertEqual(existente.nombre, "Proyecto previo")
        self.assertEqual(Organizacion.objects.count(), 1)
        self.assertFalse(get_user_model().objects.exists())

    def test_primera_ejecucion_sin_contrasena_no_crea_registros(self):
        with self.assertRaisesMessage(CommandError, "SPLITHOME_DEMO_PASSWORD"):
            self.sembrar(password="")
        self.assertFalse(Organizacion.objects.exists())
        self.assertFalse(get_user_model().objects.exists())
