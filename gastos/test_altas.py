from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import Client, TransactionTestCase
from django.urls import reverse

from organizaciones.models import Membresia, Organizacion

from .models import Categoria, Gasto
from .servicios import guardar_gasto
from .tests import BaseGastos, png


def datos(categoria, miembro, envio):
    return {
        "descripcion": "Despensa", "importe": "100.00", "fecha": "2026-12-13",
        "categoria": categoria.pk, "pagador": miembro.pk, "modalidad": "iguales",
        "participantes": [miembro.pk], "envio": envio, "ticket": png(),
    }


class PruebasAltaIdempotente(BaseGastos):
    def token(self):
        respuesta = self.client.get(self.url("nuevo"))
        return respuesta.context["form"].initial["envio"]

    def test_mismo_formulario_devuelve_mismo_gasto_sin_reescribirlo(self):
        self.client.force_login(self.miembro)
        envio = self.token()
        nuevo = self.client.post(self.url("nuevo"), datos(self.categoria, self.m_miembro, envio))
        gasto = Gasto.objects.get()
        reintento = self.client.post(self.url("nuevo"), {"envio": envio})
        self.assertEqual(nuevo.url, reintento.url)
        self.assertEqual(Gasto.objects.count(), 1)
        self.assertEqual(gasto.historial.count(), 1)
        self.assertEqual(gasto.repartos.count(), 1)
        gasto.refresh_from_db()
        self.assertEqual(gasto.descripcion, "Despensa")

    def test_dos_formularios_permiten_gastos_legitimos_identicos(self):
        self.client.force_login(self.miembro)
        for _ in range(2):
            self.assertEqual(self.client.post(
                self.url("nuevo"), datos(self.categoria, self.m_miembro, self.token())
            ).status_code, 302)
        self.assertEqual(Gasto.objects.filter(descripcion="Despensa", importe_centavos=10000).count(), 2)

    def test_firma_obligatoria_y_ligada_a_la_membresia_y_casa(self):
        self.client.force_login(self.admin)
        token_ajeno = self.token()
        Membresia.objects.create(
            organizacion=self.otra, usuario=self.miembro, rol=Membresia.Rol.MIEMBRO
        )
        self.client.force_login(self.miembro)
        otro_token = self.client.get(self.url("nuevo", casa=self.otra)).context["form"].initial["envio"]
        for token in ("", "manipulado", token_ajeno, otro_token):
            with self.subTest(token=token[:8]):
                respuesta = self.client.post(self.url("nuevo"), datos(self.categoria, self.m_miembro, token))
                self.assertIn("envio", respuesta.context["form"].errors)
        self.assertFalse(Gasto.objects.exists())

    def test_envio_invalido_puede_corregirse_con_el_mismo_token(self):
        self.client.force_login(self.miembro)
        envio = self.token()
        incompleto = datos(self.categoria, self.m_miembro, envio)
        incompleto["importe"] = "0"
        respuesta = self.client.post(self.url("nuevo"), incompleto)
        self.assertIn("importe", respuesta.context["form"].errors)
        self.assertEqual(respuesta.context["form"]["envio"].value(), envio)
        self.assertEqual(self.client.post(
            self.url("nuevo"), datos(self.categoria, self.m_miembro, envio)
        ).status_code, 302)
        self.assertEqual(Gasto.objects.count(), 1)


class PruebasAltaConcurrente(TransactionTestCase):
    def test_dos_posts_simultaneos_crean_solo_un_gasto(self):
        carpeta = self.enterContext(TemporaryDirectory())
        self.enterContext(self.settings(ARCHIVOS_PRIVADOS_ROOT=carpeta))
        usuario = get_user_model().objects.create_user(username="alta", email="alta@example.test")
        casa = Organizacion.objects.create(nombre="Casa", slug="casa", estado="aprobada")
        miembro = Membresia.objects.create(organizacion=casa, usuario=usuario, rol="administrador")
        categoria = Categoria.objects.create(organizacion=casa, nombre="Despensa")
        url = reverse("gastos:nuevo", args=[casa.slug])
        self.client.force_login(usuario)
        envio = self.client.get(url).context["form"].initial["envio"]
        barrera = Barrier(2)

        def guardar_a_la_vez(*args, **kwargs):
            barrera.wait(timeout=10)
            return guardar_gasto(*args, **kwargs)

        def enviar():
            try:
                cliente = Client()
                cliente.force_login(usuario)
                respuesta = cliente.post(url, datos(categoria, miembro, envio))
                return respuesta.status_code, respuesta.headers.get("Location")
            finally:
                connections.close_all()

        with patch("gastos.views.guardar_gasto", side_effect=guardar_a_la_vez):
            with ThreadPoolExecutor(max_workers=2) as ejecutor:
                resultados = list(ejecutor.map(lambda _: enviar(), range(2)))
        gasto = Gasto.objects.get()
        esperado = reverse("gastos:detalle", args=[casa.slug, gasto.pk])
        self.assertEqual(resultados, [(302, esperado), (302, esperado)])
        self.assertEqual(gasto.historial.count(), 1)
        self.assertEqual(gasto.repartos.count(), 1)
        self.assertTrue(gasto.ticket.storage.exists(gasto.ticket.name))
