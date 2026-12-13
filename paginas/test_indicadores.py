from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from organizaciones.models import Organizacion

from .indicadores import VERSION_CASAS, total_casas_publico


class PruebasIndicadores(TestCase):
    def setUp(self):
        cache.delete(VERSION_CASAS)
        self.addCleanup(cache.delete, VERSION_CASAS)

    def test_cache_contiene_solo_conteo_y_se_invalida_al_confirmar_cambios(self):
        self.assertEqual(total_casas_publico(), 0)
        with self.assertNumQueries(0):
            self.assertEqual(total_casas_publico(), 0)

        with self.captureOnCommitCallbacks(execute=True):
            casa = Organizacion.objects.create(nombre="Casa privada", slug="privada", estado="aprobada")
            self.assertEqual(total_casas_publico(), 0)
        respuesta = self.client.get(reverse("inicio"))
        self.assertContains(respuesta, 'data-casas-aprobadas="1"')
        self.assertNotContains(respuesta, "Casa privada")

        with self.captureOnCommitCallbacks(execute=True):
            casa.delete()
        self.assertEqual(total_casas_publico(), 0)

    def test_accion_de_admin_invalida_cache_tras_aprobar(self):
        casa = Organizacion.objects.create(nombre="Pendiente", slug="pendiente")
        admin = get_user_model().objects.create_superuser(username="admin", email="admin@example.test")
        self.client.force_login(admin)
        self.assertEqual(total_casas_publico(), 0)
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.post(reverse("admin:organizaciones_organizacion_changelist"), {
                "action": "aprobar_organizaciones", "_selected_action": str(casa.pk), "index": "0",
            })
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(total_casas_publico(), 1)

    def test_cache_html_se_reutiliza_y_se_invalida_con_los_datos(self):
        from unittest.mock import patch

        from .views import VistaInicio

        ruta = reverse("inicio")
        primero = self.client.get(ruta)
        self.assertContains(primero, 'data-casas-aprobadas="0"')
        with patch.object(VistaInicio, "get_context_data", side_effect=AssertionError("Render repetido")):
            with self.assertNumQueries(0):
                caliente = self.client.get(ruta)
        self.assertEqual(primero.content, caliente.content)
        self.assertFalse(caliente.cookies)
        self.assertNotContains(caliente, "csrfmiddlewaretoken")

        with self.captureOnCommitCallbacks(execute=True):
            Organizacion.objects.create(nombre="Nueva", slug="nueva", estado="aprobada")
        self.assertContains(self.client.get(ruta), 'data-casas-aprobadas="1"')

    def test_usuarios_y_avisos_privados_quedan_fuera_del_cache_html(self):
        from django.test import Client

        ruta = reverse("inicio")
        publica = self.client.get(ruta).content
        usuario = get_user_model().objects.create_user(username="persona", email="privado@example.test")
        cliente = Client()
        cliente.force_login(usuario)
        privada = cliente.get(ruta)
        self.assertContains(privada, usuario.email)
        self.assertContains(privada, "csrfmiddlewaretoken")
        self.assertIn("no-store", privada["Cache-Control"])

        cliente.post(reverse("account_logout"))
        salida = cliente.get(ruta)
        self.assertNotEqual(salida.content, publica)
        self.assertNotContains(salida, usuario.email)
        self.assertIn("no-store", salida["Cache-Control"])
        self.assertEqual(self.client.get(ruta).content, publica)
