from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connections
from django.test import Client, TransactionTestCase

from organizaciones.models import Membresia, Organizacion

from .models import Categoria, Gasto
from .servicios import cambiar_estado, eliminar_categoria, guardar_gasto
from .tests import BaseGastos


class PruebasEliminarCategoria(BaseGastos):
    def test_admin_elimina_categoria_sin_gastos_con_confirmacion_y_csrf(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.admin)
        edicion = self.url("categoria_editar", self.categoria.pk)
        eliminar = self.url("categoria_eliminar", self.categoria.pk)
        respuesta = cliente.get(edicion)
        self.assertEqual(respuesta.context["form"]["nombre"].value(), self.categoria.nombre)
        self.assertContains(respuesta, "Confirmar eliminación")
        self.assertEqual(cliente.post(eliminar).status_code, 403)
        self.assertTrue(Categoria.objects.filter(pk=self.categoria.pk).exists())
        token = cliente.cookies["csrftoken"].value
        respuesta = cliente.post(eliminar, {"csrfmiddlewaretoken": token}, follow=True)
        self.assertRedirects(respuesta, self.url("categorias"))
        self.assertContains(respuesta, "Categoría eliminada.")
        self.assertFalse(Categoria.objects.filter(pk=self.categoria.pk).exists())

    def test_categoria_con_gastos_de_cualquier_estado_no_se_elimina(self):
        self.client.force_login(self.admin)
        for estado in Gasto.Estado:
            with self.subTest(estado=estado):
                categoria = Categoria.objects.create(organizacion=self.casa, nombre=estado.label)
                gasto = self.crear_gasto(categoria_id=categoria.pk)
                Gasto.objects.filter(pk=gasto.pk).update(estado=estado)
                edicion = self.url("categoria_editar", categoria.pk)
                eliminar = self.url("categoria_eliminar", categoria.pk)
                self.assertNotContains(self.client.get(edicion), "Confirmar eliminación")
                respuesta = self.client.post(eliminar, follow=True)
                self.assertRedirects(respuesta, edicion)
                self.assertContains(respuesta, "Puedes desactivarla.")
                self.assertTrue(Categoria.objects.filter(pk=categoria.pk).exists())
                self.assertTrue(Gasto.objects.filter(pk=gasto.pk, categoria=categoria, estado=estado).exists())

    def test_categoria_usada_puede_desactivarse_y_reactivarse_sin_cambiar_historial(self):
        gasto = self.crear_gasto()
        self.aprobar(gasto)
        edicion = self.url("categoria_editar", self.categoria.pk)
        eliminar = self.url("categoria_eliminar", self.categoria.pk)
        self.client.force_login(self.admin)

        def comprobantes():
            return tuple(
                b"".join(self.client.get(self.url(vista, gasto.pk)).streaming_content)
                for vista in ("ticket", "miniatura")
            )

        self.assertNotEqual(self.saldos()[self.m_miembro.pk], 0)
        for estado in (Gasto.Estado.APROBADO, Gasto.Estado.ANULADO):
            with self.subTest(estado=estado):
                if estado == Gasto.Estado.ANULADO:
                    cambiar_estado(self.m_admin, gasto.pk, "anular", "Corrección histórica")
                repartos = list(gasto.repartos.values())
                historial = list(gasto.historial.values())
                saldos_antes = self.saldos()
                archivos = comprobantes()
                self.assertTrue(all(archivos))
                self.assertRedirects(self.client.post(eliminar), edicion)
                self.assertRedirects(
                    self.client.post(edicion, {"nombre": self.categoria.nombre}), self.url("categorias"),
                )
                formulario = self.client.get(edicion)
                self.assertEqual(formulario.context["form"]["nombre"].value(), self.categoria.nombre)
                self.assertFalse(formulario.context["form"]["activa"].value())
                self.assertContains(formulario, "Está desactivada.")
                with self.assertRaises(ValidationError):
                    guardar_gasto(self.m_admin, **self.valores())
                self.assertRedirects(
                    self.client.post(edicion, {"nombre": self.categoria.nombre, "activa": "on"}),
                    self.url("categorias"),
                )
                self.categoria.refresh_from_db()
                gasto.refresh_from_db()
                self.assertTrue(self.categoria.activa)
                self.assertEqual((gasto.estado, gasto.categoria_id), (estado, self.categoria.pk))
                self.assertEqual(list(gasto.repartos.values()), repartos)
                self.assertEqual(list(gasto.historial.values()), historial)
                self.assertEqual(self.saldos(), saldos_antes)
                self.assertEqual(comprobantes(), archivos)

    def test_solo_admin_de_la_casa_puede_eliminar(self):
        eliminar = self.url("categoria_eliminar", self.categoria.pk)
        self.assertEqual(self.client.post(eliminar).status_code, 302)
        self.client.force_login(self.miembro)
        self.assertEqual(self.client.post(eliminar).status_code, 403)
        self.client.force_login(self.ajeno)
        self.assertEqual(self.client.post(eliminar).status_code, 404)
        self.assertEqual(self.client.post(self.url("categoria_eliminar", self.categoria.pk, casa=self.otra)).status_code, 404)
        self.assertTrue(Categoria.objects.filter(pk=self.categoria.pk).exists())

    def test_get_no_elimina_y_casa_archivada_impide_post(self):
        self.client.force_login(self.admin)
        eliminar = self.url("categoria_eliminar", self.categoria.pk)
        self.assertEqual(self.client.get(eliminar).status_code, 405)
        self.casa.estado = Organizacion.Estado.ARCHIVADA
        self.casa.save(update_fields=["estado"])
        self.assertEqual(self.client.post(eliminar).status_code, 403)
        self.assertTrue(Categoria.objects.filter(pk=self.categoria.pk).exists())


class PruebasCarreraCategoria(TransactionTestCase):
    def test_eliminar_y_registrar_gasto_simultaneos_no_pueden_completarse_ambos(self):
        casa = Organizacion.objects.create(nombre="Carrera", slug="carrera", estado=Organizacion.Estado.APROBADA)
        persona = get_user_model().objects.create_user("admin")
        admin = casa.membresias.create(usuario=persona, rol=Membresia.Rol.ADMINISTRADOR)
        categoria = Categoria.objects.create(organizacion=casa, nombre="Despensa")
        categoria_id = categoria.pk
        turno = Barrier(2, timeout=10)

        def registrar():
            guardar_gasto(
                admin, descripcion="Comida", fecha=date(2026, 12, 14), categoria_id=categoria_id,
                pagador_id=admin.pk, importe_centavos=100, modalidad=Gasto.Modalidad.IGUALES,
                participantes=[(admin.pk, None)],
            )

        def ejecutar(operacion):
            try:
                turno.wait()
                operacion()
            except ValidationError:
                return False
            finally:
                connections.close_all()
            return True

        with ThreadPoolExecutor(max_workers=2) as ejecutor:
            eliminado, registrado = ejecutor.map(ejecutar, (lambda: eliminar_categoria(admin, categoria_id), registrar))
        self.assertCountEqual([eliminado, registrado], [True, False])
        self.assertEqual(Categoria.objects.filter(pk=categoria_id).exists(), registrado)
        self.assertEqual(Gasto.objects.filter(categoria_id=categoria_id).exists(), registrado)
