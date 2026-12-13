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
