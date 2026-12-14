from concurrent.futures import ThreadPoolExecutor
from datetime import date
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import close_old_connections
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse

from gastos.liquidaciones import _aplicar_evento
from gastos.models import Categoria, EventoStripe, Gasto, Liquidacion, Reparto
from gastos.servicios import cambiar_estado, salir_de_casa

from .gestion import gestionar_cuenta, solicitar_cierre, transferir_casa
from .models import MEMBRESIA_HABILITADA, AccionAdministrativa, Membresia, Organizacion, SolicitudCierre
from .permisos import GRUPO_PLATAFORMA

User = get_user_model()
Estado = Organizacion.Estado


def cuenta(nombre, **kwargs):
    return User.objects.create_user(
        nombre, email=f"{nombre}@example.test", password="Prueba-segura-9302", **kwargs,
    )


class PruebasPlataforma(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.plataforma = cuenta("plataforma", is_staff=True)
        cls.plataforma.groups.add(Group.objects.get(name=GRUPO_PLATAFORMA))
        cls.duena = cuenta("duena")
        cls.miembro = cuenta("miembro")
        cls.ajena = cuenta("ajena")
        cls.casa = Organizacion.objects.create(nombre="Casa de prueba", slug="casa-prueba", estado=Estado.APROBADA)
        cls.admin_casa = cls.casa.membresias.create(usuario=cls.duena, rol=Membresia.Rol.ADMINISTRADOR)
        cls.membresia = cls.casa.membresias.create(usuario=cls.miembro, rol=Membresia.Rol.MIEMBRO)

    def accion_casa(self, accion, casa=None, solicitud=None, **datos):
        argumentos = [casa or self.casa.pk]
        if solicitud:
            argumentos.append(solicitud.pk)
        argumentos.append(accion)
        ruta = reverse("plataforma:resolver_cierre" if solicitud else "plataforma:accion_casa", args=argumentos)
        return self.client.post(ruta, {"motivo": "Motivo de revisión", **datos})

    def config(self, **datos):
        ruta = reverse("organizaciones:configuracion", args=[self.casa.slug])
        return self.client.post(ruta, datos) if datos else self.client.get(ruta)

    def gasto(self, estado=Gasto.Estado.APROBADO):
        categoria = Categoria.objects.create(organizacion=self.casa, nombre="Prueba")
        return Gasto.objects.create(
            organizacion=self.casa, categoria=categoria, autor=self.admin_casa, pagador=self.admin_casa,
            descripcion="Recibo histórico", fecha=date(2026, 12, 13), importe_centavos=20000,
            modalidad=Gasto.Modalidad.IGUALES, estado=estado,
        )

    def test_ingreso_global_y_cache_privada(self):
        EmailAddress.objects.create(user=self.plataforma, email=self.plataforma.email, primary=True, verified=True)
        respuesta = self.client.post(reverse("account_login"), {
            "login": self.plataforma.email, "password": "Prueba-segura-9302",
        })
        self.assertRedirects(respuesta, reverse("plataforma:inicio"))
        self.assertIn("no-store", self.client.get(reverse("plataforma:inicio"))["Cache-Control"])

    def test_aislamiento_y_post_csrf(self):
        ruta = reverse("plataforma:inicio")
        self.assertEqual(self.client.get(ruta).status_code, 302)
        self.client.force_login(self.duena)
        self.assertEqual(self.client.get(ruta).status_code, 403)
        self.assertEqual(self.accion_casa("suspender").status_code, 403)
        self.client.force_login(self.miembro)
        self.assertEqual(self.config().status_code, 403)
        self.client.force_login(self.ajena)
        self.assertEqual(self.config().status_code, 404)
        protegido = Client(enforce_csrf_checks=True)
        protegido.force_login(self.plataforma)
        accion = reverse("plataforma:accion_casa", args=[self.casa.pk, "suspender"])
        self.assertEqual(protegido.get(accion).status_code, 405)
        self.assertEqual(protegido.post(accion, {"motivo": "Sin token"}).status_code, 403)

    def test_revision_de_casas_y_transiciones(self):
        pendiente = Organizacion.objects.create(nombre="Solicitud Nueva", slug="solicitud-nueva")
        rechazada = Organizacion.objects.create(nombre="Otra Casa", slug="otra-casa")
        self.client.force_login(self.plataforma)
        listado = self.client.get(reverse("plataforma:casas"), {"q": "solicitud", "estado": Estado.PENDIENTE})
        self.assertContains(listado, "Solicitud Nueva")
        self.assertNotContains(listado, "Otra Casa")
        self.assertEqual(self.accion_casa("aprobar", pendiente.pk).status_code, 302)
        self.assertEqual(self.accion_casa("aprobar", pendiente.pk).status_code, 400)
        self.assertEqual(self.accion_casa("rechazar", rechazada.pk).status_code, 302)
        pendiente.refresh_from_db()
        rechazada.refresh_from_db()
        self.assertEqual(pendiente.estado, Estado.APROBADA)
        self.assertEqual(rechazada.estado, Estado.RECHAZADA)
        self.assertTrue(AccionAdministrativa.objects.filter(actor=self.plataforma, accion="aprobar").exists())

    def test_suspension_con_reserva_y_reactivacion(self):
        pago = Liquidacion.objects.create(
            organizacion=self.casa, deudor=self.membresia, acreedor=self.admin_casa, importe_centavos=20000,
        )
        self.client.force_login(self.plataforma)
        self.assertEqual(self.accion_casa("suspender").status_code, 400)
        pago.estado = Liquidacion.Estado.EXPIRADA
        pago.save(update_fields=["estado"])
        self.assertEqual(self.accion_casa("suspender").status_code, 302)
        self.client.force_login(self.duena)
        detalle = reverse("organizaciones:detalle", args=[self.casa.slug])
        self.assertEqual(self.client.get(detalle).status_code, 404)
        self.client.force_login(self.plataforma)
        self.assertEqual(self.accion_casa("reactivar").status_code, 302)
        self.client.force_login(self.duena)
        self.assertEqual(self.client.get(detalle).status_code, 200)

    def test_configurar_y_transferir_sin_cambiar_slug(self):
        self.client.force_login(self.duena)
        self.assertEqual(self.config(accion="guardar", nombre="Casa renovada", descripcion="Descripción nueva").status_code, 302)
        self.casa.refresh_from_db()
        self.assertEqual((self.casa.nombre, self.casa.slug, self.casa.descripcion), (
            "Casa renovada", "casa-prueba", "Descripción nueva",
        ))
        otra = Organizacion.objects.create(nombre="Otra casa", slug="ajena")
        fuera = otra.membresias.create(usuario=self.ajena, rol=Membresia.Rol.MIEMBRO)
        self.assertEqual(self.config(accion="transferir", destino=fuera.pk).status_code, 404)
        self.assertEqual(self.config(accion="transferir", destino=self.membresia.pk).status_code, 302)
        self.assertEqual(self.config().status_code, 403)
        self.client.force_login(self.miembro)
        self.assertEqual(self.config().status_code, 200)
        self.assertFalse(self.miembro.has_perm("organizaciones.aprobar_organizacion"))

    def test_cierre_revalida_saldos_y_guarda_historial(self):
        self.client.force_login(self.duena)
        self.assertEqual(self.config(accion="solicitar", motivo="Fin del periodo").status_code, 302)
        cierre = self.casa.cierres.get()
        gasto = self.gasto()
        reparto = Reparto.objects.create(gasto=gasto, participante=self.membresia, importe_centavos=20000)
        self.client.force_login(self.plataforma)
        self.assertContains(self.accion_casa("archivar", solicitud=cierre), "saldos", status_code=400)
        reparto.participante = self.admin_casa
        reparto.save(update_fields=["participante"])
        with TemporaryDirectory() as temporales, self.settings(ARCHIVOS_PRIVADOS_ROOT=temporales):
            gasto.ticket.save("prueba.jpg", ContentFile(b"evidencia"), save=True)
            self.assertEqual(self.accion_casa("eliminar", solicitud=cierre, confirmacion=self.casa.slug).status_code, 400)
            self.assertEqual(self.accion_casa("archivar", solicitud=cierre).status_code, 302)
            self.casa.refresh_from_db()
            cierre.refresh_from_db()
            self.assertEqual((self.casa.estado, cierre.estado), (Estado.ARCHIVADA, SolicitudCierre.Estado.APROBADA))
            self.assertEqual((cierre.solicitada_por, cierre.resuelta_por), (self.duena, self.plataforma))
            detalle = reverse("gastos:detalle", args=[self.casa.slug, gasto.pk])
            ticket = reverse("gastos:ticket", args=[self.casa.slug, gasto.pk])
            self.client.force_login(self.miembro)
            self.assertContains(self.client.get(detalle), "Recibo histórico")
            self.assertContains(self.client.get(detalle), "solo lectura")
            descarga = self.client.get(ticket)
            self.assertEqual(b"".join(descarga.streaming_content), b"evidencia")
            self.assertEqual(self.client.post(reverse("gastos:iniciar_pago", args=[self.casa.slug])).status_code, 403)
            self.client.force_login(self.duena)
            self.assertEqual(self.config(accion="guardar", nombre="Cambio").status_code, 403)
            self.assertEqual(self.client.get(reverse("organizaciones:invitar", args=[self.casa.slug])).status_code, 403)
            self.assertEqual(self.client.get(reverse("gastos:editar", args=[self.casa.slug, gasto.pk])).status_code, 403)
            self.client.force_login(self.ajena)
            self.assertEqual(self.client.get(ticket).status_code, 404)

    def test_cancelar_rechazar_y_nueva_solicitud(self):
        self.client.force_login(self.duena)
        self.config(accion="solicitar", motivo="Antes")
        primera = self.casa.cierres.get()
        self.assertEqual(self.config(accion="solicitar", motivo="Otra pendiente").status_code, 400)
        self.assertEqual(self.config(accion="cancelar", motivo="Ahora seguimos", solicitud=primera.pk).status_code, 302)
        primera.refresh_from_db()
        self.assertEqual(primera.estado, SolicitudCierre.Estado.CANCELADA)
        self.config(accion="solicitar", motivo="Nueva revisión")
        nueva = self.casa.cierres.get(estado=SolicitudCierre.Estado.PENDIENTE)
        self.client.force_login(self.plataforma)
        self.assertEqual(self.accion_casa("rechazar_cierre", solicitud=nueva).status_code, 302)
        nueva.refresh_from_db()
        self.assertEqual(nueva.estado, SolicitudCierre.Estado.RECHAZADA)

    def test_eliminar_casa_vacia_solo_con_confirmacion_y_con_auditoria(self):
        vacia = Organizacion.objects.create(nombre="Casa vacía", slug="casa-vacia", estado=Estado.APROBADA)
        vacia.membresias.create(usuario=self.duena, rol=Membresia.Rol.ADMINISTRADOR)
        pk = vacia.pk
        self.client.force_login(self.plataforma)
        self.assertEqual(self.accion_casa("eliminar", pk, confirmacion="equivocada").status_code, 400)
        self.assertFalse(SolicitudCierre.objects.filter(casa_id_original=pk).exists())
        self.assertRedirects(self.accion_casa("eliminar", pk, confirmacion=vacia.slug), reverse("plataforma:casas"))
        self.assertFalse(Organizacion.objects.filter(pk=pk).exists())
        registro = SolicitudCierre.objects.get(casa_id_original=pk)
        self.assertEqual((registro.organizacion, registro.solicitada_por, registro.resuelta_por), (None, self.plataforma, self.plataforma))
        self.assertTrue(AccionAdministrativa.objects.filter(casa_id_original=pk, accion="eliminar").exists())

    def test_no_cierra_con_gasto_pendiente(self):
        self.gasto(Gasto.Estado.REVISION)
        self.client.force_login(self.duena)
        respuesta = self.config(accion="solicitar", motivo="Todavía no")
        self.assertContains(respuesta, "gastos pendientes", status_code=400)
        self.assertFalse(self.casa.cierres.exists())

    def test_webhook_tardio_no_reabre_liquidacion_en_casa_archivada(self):
        pago = Liquidacion.objects.create(
            organizacion=self.casa, deudor=self.membresia, acreedor=self.admin_casa, importe_centavos=20000,
            estado=Liquidacion.Estado.EXPIRADA,
        )
        self.client.force_login(self.plataforma)
        self.assertEqual(self.accion_casa("archivar").status_code, 302)
        with patch("gastos.liquidaciones._validar_sesion"):
            for _ in range(2):
                _aplicar_evento(pago, {"id": "evt_tardio", "type": "checkout.session.expired"}, {"payment_status": "unpaid"})
        pago.refresh_from_db()
        self.assertEqual(pago.estado, Liquidacion.Estado.EXPIRADA)
        self.assertEqual(EventoStripe.objects.filter(liquidacion=pago).count(), 1)

    def test_cuentas_sin_autodesactivacion_y_con_auditoria(self):
        with self.assertRaisesMessage(ValidationError, "propia cuenta"):
            gestionar_cuenta(self.plataforma, self.plataforma.pk, False, "Verifica protección")
        with self.assertRaisesMessage(ValidationError, "Transfiere"):
            gestionar_cuenta(self.plataforma, self.duena.pk, False, "Conserva un administrador")
        self.client.force_login(self.plataforma)
        ruta = reverse("plataforma:accion_cuenta", args=[self.miembro.pk, "desactivar"])
        self.assertEqual(self.client.post(ruta, {"motivo": "Solicitud de la cuenta"}).status_code, 302)
        self.miembro.refresh_from_db()
        self.assertFalse(self.miembro.is_active)
        self.assertTrue(self.membresia.activa)
        self.assertTrue(AccionAdministrativa.objects.filter(cuenta=self.miembro, accion="desactivar_cuenta").exists())
        ruta = reverse("plataforma:accion_cuenta", args=[self.miembro.pk, "activar"])
        self.assertEqual(self.client.post(ruta, {"motivo": "Cuenta recuperada"}).status_code, 302)

    def test_admin_desactivado_no_cuenta_para_salida_ni_puede_recibir_transferencia(self):
        self.membresia.rol = Membresia.Rol.ADMINISTRADOR
        self.membresia.save(update_fields=["rol"])
        gestionar_cuenta(self.plataforma, self.miembro.pk, False, "Segunda cuenta desactivada")
        self.client.force_login(self.duena)
        ruta_salida = reverse("gastos:salir", args=[self.casa.slug])
        self.assertContains(self.client.post(ruta_salida), "al menos una persona administradora")
        self.assertContains(
            self.config(accion="transferir", destino=self.membresia.pk),
            "otra persona activa", status_code=400,
        )
        self.admin_casa.refresh_from_db()
        self.assertTrue(self.admin_casa.activa)
        gestionar_cuenta(self.plataforma, self.miembro.pk, True, "Cuenta habilitada")
        self.assertEqual(self.config(accion="transferir", destino=self.membresia.pk).status_code, 302)
        self.assertRedirects(self.client.post(ruta_salida), reverse("organizaciones:lista"))
        self.assertEqual(
            self.casa.membresias.get(MEMBRESIA_HABILITADA, rol=Membresia.Rol.ADMINISTRADOR).pk,
            self.membresia.pk,
        )


class PruebasCarrerasCuenta(TransactionTestCase):
    def setUp(self):
        self.plataforma = User.objects.create_superuser("plataforma")
        self.casa = Organizacion.objects.create(nombre="Carrera", slug="carrera", estado=Estado.APROBADA)
        self.origen = self.casa.membresias.create(usuario=cuenta("origen"), rol=Membresia.Rol.ADMINISTRADOR)
        self.destino = self.casa.membresias.create(usuario=cuenta("destino"), rol=Membresia.Rol.MIEMBRO)

    def ejecutar_en_paralelo(self, primera, segunda):
        turno = Barrier(2, timeout=10)

        def ejecutar(operacion):
            try:
                turno.wait()
                operacion()
            except ValidationError:
                return False
            finally:
                close_old_connections()
            return True

        with ThreadPoolExecutor(max_workers=2) as ejecutor:
            return list(ejecutor.map(ejecutar, (primera, segunda)))

    def desactivar_destino(self):
        gestionar_cuenta(self.plataforma, self.destino.usuario_id, False, "Desactivación simultánea")

    def test_salida_y_desactivacion_simultaneas_conservan_un_admin_habilitado(self):
        self.destino.rol = Membresia.Rol.ADMINISTRADOR
        self.destino.save(update_fields=["rol"])
        resultados = self.ejecutar_en_paralelo(lambda: salir_de_casa(self.origen), self.desactivar_destino)
        self.assertCountEqual(resultados, [True, False])
        self.assertEqual(self.casa.membresias.filter(MEMBRESIA_HABILITADA, rol=Membresia.Rol.ADMINISTRADOR).count(), 1)

    def test_transferencia_y_desactivacion_simultaneas_conservan_un_admin_habilitado(self):
        resultados = self.ejecutar_en_paralelo(
            lambda: transferir_casa(self.origen, self.destino.pk), self.desactivar_destino,
        )
        self.assertCountEqual(resultados, [True, False])
        self.assertEqual(self.casa.membresias.filter(MEMBRESIA_HABILITADA, rol=Membresia.Rol.ADMINISTRADOR).count(), 1)

    def test_aprobacion_y_desactivacion_simultaneas_no_dejan_deuda_inaccesible(self):
        gasto = Gasto.objects.create(
            organizacion=self.casa, categoria=Categoria.objects.create(organizacion=self.casa, nombre="Luz"),
            autor=self.origen, pagador=self.origen, importe_centavos=1000,
            descripcion="Recibo", fecha=date(2026, 12, 13), modalidad=Gasto.Modalidad.IGUALES,
            estado=Gasto.Estado.REVISION, ticket="fixture.pdf",
        )
        Reparto.objects.create(gasto=gasto, participante=self.destino, importe_centavos=1000)
        aprobada, desactivada = self.ejecutar_en_paralelo(
            lambda: cambiar_estado(self.origen, gasto.pk, "aprobar", ""), self.desactivar_destino,
        )
        self.assertCountEqual([aprobada, desactivada], [True, False])
        gasto.refresh_from_db()
        self.assertEqual(gasto.estado == Gasto.Estado.APROBADO, aprobada)
        self.assertEqual(User.objects.get(pk=self.destino.usuario_id).is_active, aprobada)


class PruebasCarreraCierre(TransactionTestCase):
    def test_dos_solicitudes_concurrentes_solo_crean_un_cierre(self):
        duena = cuenta("concurrente")
        casa = Organizacion.objects.create(nombre="Carrera", slug="carrera", estado=Estado.APROBADA)
        membresia = casa.membresias.create(usuario=duena, rol=Membresia.Rol.ADMINISTRADOR)
        turno = Barrier(2, timeout=10)

        def solicitar():
            close_old_connections()
            try:
                turno.wait()
                solicitar_cierre(membresia, "Solicitud simultánea")
            except ValidationError:
                return False
            finally:
                close_old_connections()
            return True

        with ThreadPoolExecutor(max_workers=2) as ejecutor:
            resultados = list(ejecutor.map(lambda _: solicitar(), range(2)))
        self.assertCountEqual(resultados, [True, False])
        self.assertEqual(casa.cierres.count(), 1)
