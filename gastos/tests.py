from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from io import BytesIO
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
from uuid import UUID

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connections
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from django.urls import reverse
from PIL import Image
from pypdf import PdfWriter

from organizaciones.gestion import gestionar_cuenta
from organizaciones.models import Membresia, Organizacion

from .archivos import MAX_BYTES, preparar_ticket
from .models import Categoria, Gasto, Liquidacion
from .repartos import calcular_reparto
from .saldos import membresias_con_saldo, proponer_liquidaciones
from .servicios import cambiar_estado, guardar_gasto, salir_de_casa


def png():
    contenido = BytesIO()
    Image.new("RGB", (1280, 640), "white").save(contenido, "PNG")
    return SimpleUploadedFile("compra.png", contenido.getvalue(), content_type="image/png")


def pdf():
    contenido = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=144, height=144)
    writer.write(contenido)
    return SimpleUploadedFile("compra.pdf", contenido.getvalue(), content_type="application/pdf")


class PruebasReparto(SimpleTestCase):
    def test_iguales_asigna_sobrantes_por_uuid(self):
        ids = [UUID(int=n) for n in (3, 1, 2)]
        partes = calcular_reparto(10000, Gasto.Modalidad.IGUALES, [(id_, None) for id_ in ids])
        self.assertEqual(partes, [(UUID(int=n), cuota, None) for n, cuota in (
            (1, 3334), (2, 3333), (3, 3333),
        )])

    def test_un_centavo_en_varias_partes_suma_un_centavo(self):
        reparto = calcular_reparto(1, "iguales", [(2, None), (1, None)])
        self.assertEqual(reparto, [(1, 1, None), (2, 0, None)])

    def test_porcentajes_usan_el_mayor_residuo(self):
        reparto = calcular_reparto(101, "porcentajes", [(7, Decimal("60")), (1, Decimal("40"))])
        self.assertEqual(reparto, [(1, 40, 4000), (7, 61, 6000)])
        empate = calcular_reparto(1, "porcentajes", [(7, Decimal("50")), (1, Decimal("50"))])
        self.assertEqual(empate, [(1, 1, 5000), (7, 0, 5000)])

    def test_montos_exactos(self):
        self.assertEqual(
            calcular_reparto(10000, "exactos", [(1, Decimal("15.55")), (2, Decimal("84.45"))]),
            [(1, 1555, None), (2, 8445, None)],
        )

    def test_rechaza_datos_invalidos(self):
        for importe, tipo, participantes in (
            (-1, "iguales", [(1, None)]), (0, "iguales", [(1, None)]),
            (50, "iguales", []), (50, "iguales", [(1, None), (1, None)]),
            (100, "exactos", [(1, Decimal("0.99"))]), (100, "exactos", [(1, Decimal("-1"))]),
            (100, "exactos", [(1, Decimal("1.001"))]), (100, "exactos", [(1, Decimal("0"))]),
            (100, "porcentajes", [(1, Decimal("99.99"))]),
            (100, "porcentajes", [(1, Decimal("100.01"))]),
            (100, "porcentajes", [(1, Decimal("-5")), (2, Decimal("105"))]),
            (100, "porcentajes", [(1, Decimal("33.333")), (2, Decimal("66.667"))]),
            (100, "porcentajes", [(1, Decimal("NaN"))]),
            (100, "porcentajes", [(1, None)]),
        ):
            with self.subTest(importe=importe, tipo=tipo, participantes=participantes):
                with self.assertRaises(ValidationError):
                    calcular_reparto(importe, tipo, participantes)

    def test_propuestas_satisfacen_cada_saldo_con_maximo_n_menos_uno(self):
        for saldos in [[99, -25, -30, -44], [50, -65, 25, -10], [0, 10, -10, 2, -2], [0, 0]]:
            miembros = [SimpleNamespace(pk=i, saldo=saldo) for i, saldo in enumerate(saldos)]
            pagos = proponer_liquidaciones(miembros)
            ajustes = defaultdict(int)
            for pago in pagos:
                self.assertGreater(pago.importe_centavos, 0)
                ajustes[pago.deudor.pk] += pago.importe_centavos
                ajustes[pago.acreedor.pk] -= pago.importe_centavos
            self.assertEqual([m.saldo + ajustes[m.pk] for m in miembros], [0] * len(saldos))
            self.assertLessEqual(len(pagos), max(0, sum(s != 0 for s in saldos) - 1))


class PruebasArchivos(SimpleTestCase):
    def test_imagen_y_miniatura_validas(self):
        extension, original, miniatura = preparar_ticket(png())
        self.assertEqual(extension, "png")
        with Image.open(BytesIO(original)) as imagen:
            self.assertEqual(imagen.size, (1280, 640))
        with Image.open(BytesIO(miniatura)) as imagen:
            self.assertEqual(imagen.size, (640, 320))
            self.assertEqual(imagen.format, "JPEG")

    def test_pdf_estructural_sin_miniatura(self):
        extension, original, miniatura = preparar_ticket(pdf())
        self.assertEqual(extension, "pdf")
        self.assertTrue(original.startswith(b"%PDF-"))
        self.assertIsNone(miniatura)

    def test_rechaza_tipo_contenido_invalido_y_tamano(self):
        imagen = png().read()
        archivos = [
            SimpleUploadedFile("foto.png", imagen, content_type="text/html"),
            SimpleUploadedFile("foto.jpg", imagen, content_type="image/jpeg"),
            SimpleUploadedFile("compra.png", b"sin imagen", content_type="image/png"),
            SimpleUploadedFile("compra.pdf", b"%PDF-1.7\n basura \n%%EOF", content_type="application/pdf"),
            SimpleUploadedFile("foto.png", b"x" * (MAX_BYTES + 1), content_type="image/png"),
            SimpleUploadedFile("foto.svg", b"<svg/>", content_type="image/svg+xml"),
        ]
        for archivo in archivos:
            with self.subTest(archivo=archivo.name, tipo=archivo.content_type):
                with self.assertRaises(ValidationError):
                    preparar_ticket(archivo)

    def test_rechaza_pdf_cifrado(self):
        contenido = BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=144, height=144)
        writer.encrypt("ejemplo")
        writer.write(contenido)
        archivo = SimpleUploadedFile("ticket.pdf", contenido.getvalue(), content_type="application/pdf")
        with self.assertRaises(ValidationError):
            preparar_ticket(archivo)


class BaseGastos(TestCase):
    @classmethod
    def setUpTestData(cls):
        usuario = get_user_model()
        cls.admin = usuario.objects.create_user(username="admin-casa", email="admin@example.test")
        cls.miembro = usuario.objects.create_user(username="miembro", email="miembro@example.test")
        cls.tercero = usuario.objects.create_user(username="tercero", email="tercero@example.test")
        cls.ajeno = usuario.objects.create_user(username="ajeno", email="ajeno@example.test")
        cls.plataforma = usuario.objects.create_superuser(
            username="plataforma", email="plataforma@example.test"
        )
        cls.casa = Organizacion.objects.create(nombre="Centro", slug="centro", estado="aprobada")
        cls.otra = Organizacion.objects.create(nombre="Sur", slug="sur", estado="aprobada")
        cls.m_admin = Membresia.objects.create(
            organizacion=cls.casa, usuario=cls.admin, rol=Membresia.Rol.ADMINISTRADOR
        )
        cls.m_miembro = Membresia.objects.create(
            organizacion=cls.casa, usuario=cls.miembro, rol=Membresia.Rol.MIEMBRO
        )
        cls.m_tercero = Membresia.objects.create(
            organizacion=cls.casa, usuario=cls.tercero, rol=Membresia.Rol.MIEMBRO
        )
        cls.m_ajeno = Membresia.objects.create(
            organizacion=cls.otra, usuario=cls.ajeno, rol=Membresia.Rol.ADMINISTRADOR
        )
        cls.categoria = Categoria.objects.create(organizacion=cls.casa, nombre="Alimentación")
        cls.categoria_ajena = Categoria.objects.create(organizacion=cls.otra, nombre="Luz")

    def setUp(self):
        carpeta = self.enterContext(TemporaryDirectory())
        self.enterContext(self.settings(ARCHIVOS_PRIVADOS_ROOT=carpeta))

    def url(self, vista, *argumentos, casa=None):
        return reverse(f"gastos:{vista}", args=[(casa or self.casa).slug, *argumentos])

    def valores(self, **cambios):
        datos = dict(
            descripcion="Café", fecha=date(2026, 12, 10), categoria_id=self.categoria.pk,
            pagador_id=self.m_admin.pk, importe_centavos=10000,
            modalidad=Gasto.Modalidad.IGUALES,
            participantes=[(m.pk, None) for m in [self.m_admin, self.m_miembro, self.m_tercero]],
        )
        datos.update(cambios)
        return datos

    def crear_gasto(self, autor=None, **cambios):
        return guardar_gasto(
            autor or self.m_admin, ticket_preparado=preparar_ticket(png()), **self.valores(**cambios)
        )

    def aprobar(self, gasto, autor=None):
        cambiar_estado(autor or self.m_admin, gasto.pk, "enviar", "")
        return cambiar_estado(self.m_admin, gasto.pk, "aprobar", "")

    def saldos(self):
        return {m.pk: m.saldo for m in membresias_con_saldo(self.casa)}


class PruebasFlujoYSaldos(BaseGastos):
    def test_flujo_completo_con_historial_visible_y_solo_aprobado_en_saldos(self):
        gasto = self.crear_gasto(self.m_miembro)
        self.assertEqual(gasto.estado, "borrador")
        self.assertEqual(set(self.saldos().values()), {0})
        cambiar_estado(self.m_miembro, gasto.pk, "enviar", "Revisar compra")
        self.assertEqual(set(self.saldos().values()), {0})
        cambiar_estado(self.m_admin, gasto.pk, "devolver", "Corrige el ticket")
        self.assertEqual(set(self.saldos().values()), {0})
        guardar_gasto(self.m_miembro, gasto_id=gasto.pk, **self.valores(descripcion="Café revisado"))
        self.aprobar(gasto, self.m_miembro)
        self.assertEqual(sum(self.saldos().values()), 0)
        self.assertGreater(self.saldos()[self.m_admin.pk], 0)
        cambiar_estado(self.m_admin, gasto.pk, "anular", "Compra cancelada")
        self.assertEqual(set(self.saldos().values()), {0})
        self.assertEqual(
            list(gasto.historial.order_by("fecha").values_list("anterior", "nuevo")),
            [("", "borrador"), ("borrador", "revision"), ("revision", "devuelto"),
             ("devuelto", "revision"), ("revision", "aprobado"), ("aprobado", "anulado")],
        )
        self.client.force_login(self.miembro)
        respuesta = self.client.get(self.url("detalle", gasto.pk))
        self.assertContains(respuesta, "Corrige el ticket")
        self.assertContains(respuesta, self.admin.email)
        self.assertContains(respuesta, "Aprobado → Anulado")

    def test_post_invalido_y_permisos_aunque_se_conozca_la_url(self):
        gasto = self.crear_gasto(self.m_miembro)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(self.url("estado", gasto.pk, "aprobar")).status_code, 400)
        self.assertEqual(self.client.post(self.url("estado", gasto.pk, "enviar")).status_code, 403)
        self.client.force_login(self.miembro)
        self.assertEqual(self.client.get(self.url("estado", gasto.pk, "enviar")).status_code, 405)
        self.assertEqual(self.client.post(self.url("estado", gasto.pk, "enviar")).status_code, 302)
        self.assertEqual(self.client.post(self.url("estado", gasto.pk, "aprobar")).status_code, 403)
        self.assertEqual(self.client.post(self.url("estado", gasto.pk, "anular"), {
            "comentario": "Intento",
        }).status_code, 403)
        self.assertEqual(self.client.get(self.url("editar", gasto.pk)).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(self.url("estado", gasto.pk, "devolver")).status_code, 400)
        self.assertEqual(self.client.post(self.url("estado", gasto.pk, "no-existe")).status_code, 400)
        self.assertEqual(self.client.post(self.url("estado", gasto.pk, "aprobar")).status_code, 302)
        self.assertEqual(self.client.post(self.url("estado", gasto.pk, "aprobar")).status_code, 400)

    def test_correccion_de_aprobado_recalcula_anota_y_exige_motivo(self):
        gasto = self.crear_gasto()
        self.aprobar(gasto)
        antes = self.saldos()
        with self.assertRaisesMessage(ValidationError, "motivo"):
            guardar_gasto(self.m_admin, gasto_id=gasto.pk, **self.valores(importe_centavos=300))
        guardar_gasto(
            self.m_admin, gasto_id=gasto.pk, comentario="Importe corregido",
            **self.valores(importe_centavos=300),
        )
        self.assertNotEqual(self.saldos(), antes)
        self.assertEqual(self.saldos(), {self.m_admin.pk: 200, self.m_miembro.pk: -100, self.m_tercero.pk: -100})
        self.assertEqual(gasto.historial.first().comentario, "Importe corregido")
        self.assertEqual(gasto.historial.first().anterior, "aprobado")
        self.assertEqual(gasto.historial.first().nuevo, "aprobado")
        with self.assertRaisesMessage(ValidationError, "motivo"):
            cambiar_estado(self.m_admin, gasto.pk, "anular", "")
        cambiar_estado(self.m_admin, gasto.pk, "anular", "Duplicado")
        self.assertEqual(set(self.saldos().values()), {0})

    def test_relaciones_ajenas_rechazadas_tambien_en_el_servicio(self):
        for cambio in (
            {"categoria_id": self.categoria_ajena.pk},
            {"pagador_id": self.m_ajeno.pk},
            {"participantes": [(self.m_ajeno.pk, None)]},
        ):
            with self.subTest(cambio=cambio):
                with self.assertRaises(ValidationError):
                    guardar_gasto(self.m_admin, **self.valores(**cambio))
        self.assertFalse(Gasto.objects.exists())

    def test_salida_sin_deuda_y_conserva_historial(self):
        gasto = self.crear_gasto(
            self.m_miembro, pagador_id=self.m_miembro.pk, participantes=[(self.m_miembro.pk, None)]
        )
        self.aprobar(gasto, self.m_miembro)
        self.client.force_login(self.miembro)
        self.assertEqual(self.client.get(self.url("salir")).status_code, 200)
        self.assertTrue(Membresia.objects.get(pk=self.m_miembro.pk).activa)
        self.assertRedirects(self.client.post(self.url("salir")), reverse("organizaciones:lista"))
        self.assertFalse(Membresia.objects.get(pk=self.m_miembro.pk).activa)
        self.assertEqual(gasto.pagador_id, self.m_miembro.pk)
        self.assertEqual(gasto.repartos.get().participante_id, self.m_miembro.pk)
        self.assertEqual(self.client.get(self.url("lista")).status_code, 404)

    def test_salida_rechaza_deuda_o_gastos_pendientes(self):
        gasto = self.crear_gasto()
        self.client.force_login(self.miembro)
        self.assertContains(self.client.post(self.url("salir")), "gastos pendientes")
        self.aprobar(gasto)
        self.assertContains(self.client.post(self.url("salir")), "Liquida tu saldo")
        self.assertTrue(Membresia.objects.get(pk=self.m_miembro.pk).activa)

    def test_ultimo_administrador_no_puede_salir(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.post(self.url("salir")), "al menos una persona administradora")

    def test_confirmada_cierra_deuda_y_bloquea_reapertura_por_correccion_o_anulacion(self):
        gasto = self.crear_gasto(importe_centavos=300)
        self.aprobar(gasto)
        Liquidacion.objects.create(
            organizacion=self.casa, deudor=self.m_miembro, acreedor=self.m_admin,
            importe_centavos=100, estado=Liquidacion.Estado.CONFIRMADA,
        )
        self.assertEqual(self.saldos(), {self.m_admin.pk: 100, self.m_miembro.pk: 0, self.m_tercero.pk: -100})
        self.client.force_login(self.miembro)
        self.assertEqual(self.client.post(self.url("salir")).status_code, 302)
        with self.assertRaisesMessage(ValidationError, "ya salió"):
            guardar_gasto(
                self.m_admin, gasto_id=gasto.pk, comentario="Cambio",
                **self.valores(importe_centavos=600),
            )
        with self.assertRaisesMessage(ValidationError, "ya salió"):
            cambiar_estado(self.m_admin, gasto.pk, "anular", "Cambio")
        gasto.refresh_from_db()
        self.assertEqual(gasto.importe_centavos, 300)
        self.assertEqual(gasto.estado, "aprobado")
        self.assertEqual(self.saldos()[self.m_miembro.pk], 0)

    def test_desactivar_impide_aprobar_gastos_previos_cuando_es_pagador_o_participante(self):
        por_reparto = self.crear_gasto(participantes=[(self.m_miembro.pk, None)])
        por_pagador = self.crear_gasto(
            pagador_id=self.m_miembro.pk, participantes=[(self.m_tercero.pk, None)],
        )
        solo_autoria = self.crear_gasto(self.m_miembro, participantes=[(self.m_tercero.pk, None)])
        for gasto, autor in (
            (por_reparto, self.m_admin), (por_pagador, self.m_admin), (solo_autoria, self.m_miembro),
        ):
            cambiar_estado(autor, gasto.pk, "enviar", "")
        gestionar_cuenta(self.plataforma, self.miembro.pk, False, "Baja con saldo en cero")

        self.client.force_login(self.admin)
        for gasto in (por_reparto, por_pagador):
            with self.subTest(gasto=gasto.pk):
                historial = list(gasto.historial.all())
                repartos = list(gasto.repartos.all())
                respuesta = self.client.post(self.url("estado", gasto.pk, "aprobar"))
                self.assertContains(respuesta, "cuenta activas", status_code=400)
                gasto.refresh_from_db()
                self.assertEqual(gasto.estado, Gasto.Estado.REVISION)
                self.assertEqual(list(gasto.historial.all()), historial)
                self.assertEqual(list(gasto.repartos.all()), repartos)
        self.assertEqual(self.saldos()[self.m_miembro.pk], 0)
        self.assertEqual(cambiar_estado(self.m_admin, solo_autoria.pk, "aprobar", "").estado, Gasto.Estado.APROBADO)

    def test_servicio_revalida_elegibilidad_al_registrar_y_editar_borrador(self):
        borrador = self.crear_gasto()
        gestionar_cuenta(self.plataforma, self.miembro.pk, False, "Baja")
        casos = [
            self.valores(pagador_id=self.m_miembro.pk, participantes=[(self.m_tercero.pk, None)]),
            self.valores(participantes=[(self.m_miembro.pk, None)]),
        ]
        for datos in casos:
            for gasto_id in (None, borrador.pk):
                with self.subTest(datos=datos, gasto_id=gasto_id):
                    with self.assertRaisesMessage(ValidationError, "cuenta activas"):
                        guardar_gasto(self.m_admin, gasto_id=gasto_id, **datos)
        with self.assertRaisesMessage(ValidationError, "cuenta activas"):
            cambiar_estado(self.m_admin, borrador.pk, "enviar", "")

        self.assertEqual(Gasto.objects.count(), 1)
        guardar_gasto(
            self.m_admin, gasto_id=borrador.pk, **self.valores(participantes=[(self.m_tercero.pk, None)]),
        )
        self.assertEqual(self.aprobar(borrador).estado, Gasto.Estado.APROBADO)

    def test_desactivacion_conserva_historial_y_correccion_neutra_sin_reabrir_saldo(self):
        gasto = self.crear_gasto(importe_centavos=300)
        self.aprobar(gasto)
        Liquidacion.objects.create(
            organizacion=self.casa, deudor=self.m_miembro, acreedor=self.m_admin,
            importe_centavos=100, estado=Liquidacion.Estado.CONFIRMADA,
        )
        datos_anteriores = list(gasto.repartos.values_list("pk", "participante_id", "importe_centavos"))
        gestionar_cuenta(self.plataforma, self.miembro.pk, False, "Liquidó su parte")
        self.assertEqual(list(gasto.repartos.values_list("pk", "participante_id", "importe_centavos")), datos_anteriores)
        self.client.force_login(self.admin)
        formulario = self.client.get(self.url("editar", gasto.pk)).context["form"]
        self.assertIn(self.m_miembro, formulario.fields["participantes"].queryset)

        guardar_gasto(
            self.m_admin, gasto_id=gasto.pk, comentario="Corrige la descripción",
            **self.valores(importe_centavos=300, descripcion="Café molido"),
        )
        with self.assertRaisesMessage(ValidationError, "cuenta desactivada"):
            guardar_gasto(
                self.m_admin, gasto_id=gasto.pk, comentario="Aumento",
                **self.valores(importe_centavos=600),
            )
        with self.assertRaisesMessage(ValidationError, "cuenta desactivada"):
            cambiar_estado(self.m_admin, gasto.pk, "anular", "Reversión")
        gasto.refresh_from_db()
        self.assertEqual((gasto.estado, gasto.descripcion, gasto.importe_centavos), ("aprobado", "Café molido", 300))
        self.assertEqual(self.saldos()[self.m_miembro.pk], 0)

    def test_saldo_desactivado_heredado_no_bloquea_gastos_ajenos(self):
        historico = self.crear_gasto(participantes=[(self.m_miembro.pk, None)])
        self.aprobar(historico)
        # Simula un saldo generado por la versión anterior después de la desactivación.
        get_user_model().objects.filter(pk=self.miembro.pk).update(is_active=False)
        saldo_anterior = self.saldos()[self.m_miembro.pk]
        gasto = self.crear_gasto(participantes=[(self.m_tercero.pk, None)])
        self.aprobar(gasto)
        guardar_gasto(
            self.m_admin, gasto_id=gasto.pk, comentario="Corrige el importe",
            **self.valores(importe_centavos=600, participantes=[(self.m_tercero.pk, None)]),
        )
        cambiar_estado(self.m_admin, gasto.pk, "anular", "Gasto ajeno al saldo previo")
        self.assertEqual(self.saldos()[self.m_miembro.pk], saldo_anterior)
        self.assertEqual(historico.repartos.get().participante_id, self.m_miembro.pk)

    def test_pendiente_no_afecta_saldos_y_bloquea_aprobacion_incompatible_y_salida_del_pagador(self):
        self.aprobar(self.crear_gasto(importe_centavos=300, participantes=[(self.m_miembro.pk, None)]))
        gasto = self.crear_gasto(
            pagador_id=self.m_miembro.pk, importe_centavos=250, participantes=[(self.m_admin.pk, None)],
        )
        cambiar_estado(self.m_admin, gasto.pk, "enviar", "")
        Liquidacion.objects.create(
            organizacion=self.casa, deudor=self.m_miembro, acreedor=self.m_admin,
            importe_centavos=100, estado=Liquidacion.Estado.PENDIENTE,
        )
        self.assertEqual(self.saldos(), {self.m_admin.pk: 300, self.m_miembro.pk: -300, self.m_tercero.pk: 0})
        with self.assertRaisesMessage(ValidationError, "liquidación pendiente"):
            cambiar_estado(self.m_admin, gasto.pk, "aprobar", "")
        self.client.force_login(self.miembro)
        self.assertContains(self.client.post(self.url("salir")), "liquidación pendiente")
        self.assertContains(self.client.get(self.url("liquidaciones")), "liquidación pendiente")
        self.assertEqual(self.crear_gasto(participantes=[(self.m_miembro.pk, None)]).estado, "borrador")
        salir_de_casa(self.m_tercero)
        self.m_tercero.refresh_from_db()
        self.assertFalse(self.m_tercero.activa)
        gasto.refresh_from_db()
        self.assertEqual(gasto.estado, "revision")

    def test_correccion_y_anulacion_protegen_la_reserva_sin_impedir_gastos_compatibles(self):
        gasto = self.aprobar(self.crear_gasto(importe_centavos=1700, participantes=[(self.m_miembro.pk, None)]))
        Liquidacion.objects.create(
            organizacion=self.casa, deudor=self.m_miembro, acreedor=self.m_admin,
            importe_centavos=1200, estado=Liquidacion.Estado.RESERVADA,
        )
        datos = self.valores(importe_centavos=1100, participantes=[(self.m_miembro.pk, None)])
        with self.assertRaisesMessage(ValidationError, "liquidación pendiente"):
            guardar_gasto(self.m_admin, gasto_id=gasto.pk, comentario="Corrige", **datos)
        with self.assertRaisesMessage(ValidationError, "liquidación pendiente"):
            cambiar_estado(self.m_admin, gasto.pk, "anular", "Importe duplicado")
        gasto.refresh_from_db()
        self.assertEqual((gasto.importe_centavos, gasto.repartos.get().importe_centavos), (1700, 1700))
        aumento = self.aprobar(self.crear_gasto(importe_centavos=500, participantes=[(self.m_miembro.pk, None)]))
        self.assertEqual(self.saldos()[self.m_miembro.pk], -2200)
        cambiar_estado(self.m_admin, aumento.pk, "anular", "Importe duplicado")
        self.assertEqual(self.saldos()[self.m_miembro.pk], -1700)

    def test_saldos_y_propuesta_en_interfaz(self):
        self.aprobar(self.crear_gasto(importe_centavos=300))
        self.client.force_login(self.miembro)
        self.assertContains(self.client.get(self.url("saldos")), "Debe pagar")
        respuesta = self.client.get(self.url("liquidaciones"))
        self.assertContains(respuesta, self.admin.email)
        self.assertContains(respuesta, "$1.00")
        self.assertEqual(len(respuesta.context["pagos"]), 2)


class PruebasVistasGastos(BaseGastos):
    def datos_formulario(self, **cambios):
        datos = dict(
            descripcion="Compra del día", categoria=self.categoria.pk, fecha="2026-12-10",
            importe="100.00", pagador=self.m_admin.pk, modalidad="iguales",
            participantes=[m.pk for m in [self.m_admin, self.m_miembro, self.m_tercero]],
        )
        datos.update(cambios)
        return datos

    def crear_desde_formulario(self, datos):
        formulario = self.client.get(self.url("nuevo")).context["form"]
        return self.client.post(self.url("nuevo"), {**datos, "envio": formulario.initial["envio"]})

    def test_vistas_protegidas_y_organizacion_ajena(self):
        gasto = self.crear_gasto()
        urls = [
            self.url("lista"), self.url("nuevo"), self.url("detalle", gasto.pk),
            self.url("editar", gasto.pk), self.url("estado", gasto.pk, "enviar"),
            self.url("ticket", gasto.pk), self.url("miniatura", gasto.pk),
            self.url("categorias"), self.url("categoria_nueva"),
            self.url("categoria_editar", self.categoria.pk), self.url("saldos"),
            self.url("liquidaciones"), self.url("salir"),
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.ajeno)
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.plataforma)
        self.assertEqual(self.client.get(self.url("ticket", gasto.pk)).status_code, 404)

    def test_uuid_ajeno_devuelve_404_tambien_bajo_slug_propio(self):
        gasto = self.crear_gasto(
            self.m_ajeno, pagador_id=self.m_ajeno.pk, categoria_id=self.categoria_ajena.pk,
            participantes=[(self.m_ajeno.pk, None)],
        )
        self.client.force_login(self.miembro)
        for vista in ("detalle", "editar", "ticket", "miniatura"):
            self.assertEqual(self.client.get(self.url(vista, gasto.pk)).status_code, 404)
        self.assertEqual(self.client.post(self.url("estado", gasto.pk, "enviar")).status_code, 404)
        self.assertEqual(self.client.get(self.url("categoria_editar", self.categoria_ajena.pk)).status_code, 404)

    def test_formulario_con_imagen_bajo_ruta_privada_y_miniatura(self):
        self.client.force_login(self.miembro)
        self.assertContains(self.client.get(self.url("nuevo")), 'data-participante', count=3)
        respuesta = self.crear_desde_formulario(self.datos_formulario(ticket=png()))
        gasto = Gasto.objects.get()
        self.assertRedirects(respuesta, self.url("detalle", gasto.pk))
        self.assertEqual(gasto.autor, self.m_miembro)
        self.assertEqual(sorted(gasto.repartos.values_list("importe_centavos", flat=True)), [3333, 3333, 3334])
        descarga = self.client.get(self.url("ticket", gasto.pk))
        self.assertEqual(descarga["Content-Type"], "image/png")
        self.assertIn("attachment", descarga["Content-Disposition"])
        self.assertEqual(descarga["Cache-Control"], "private, no-store")
        self.assertTrue(b"".join(descarga.streaming_content).startswith(b"\x89PNG"))
        miniatura = self.client.get(self.url("miniatura", gasto.pk))
        self.assertEqual(miniatura["Content-Type"], "image/jpeg")
        self.assertTrue(b"".join(miniatura.streaming_content).startswith(b"\xff\xd8"))
        with self.settings(DEBUG=True):
            self.assertEqual(self.client.get(f"/media/{gasto.ticket.name}").status_code, 404)

    def test_edicion_http_pdf_y_conservacion_del_archivo_sin_reemplazo(self):
        self.client.force_login(self.admin)
        datos = self.datos_formulario(ticket=pdf())
        self.assertEqual(self.crear_desde_formulario(datos).status_code, 302)
        gasto = Gasto.objects.get()
        anterior = gasto.ticket.name
        self.assertFalse(gasto.miniatura)
        self.assertEqual(self.client.get(self.url("miniatura", gasto.pk)).status_code, 404)
        archivo = self.client.get(self.url("ticket", gasto.pk))
        self.assertEqual(archivo["Content-Type"], "application/pdf")
        self.assertTrue(b"".join(archivo.streaming_content).startswith(b"%PDF-"))
        self.assertContains(self.client.get(self.url("editar", gasto.pk)), "Descargar ticket actual")
        self.assertEqual(self.client.post(
            self.url("editar", gasto.pk), self.datos_formulario(descripcion="Compra corregida")
        ).status_code, 302)
        gasto.refresh_from_db()
        self.assertEqual(gasto.ticket.name, anterior)
        self.assertEqual(gasto.descripcion, "Compra corregida")
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.post(
                self.url("editar", gasto.pk), self.datos_formulario(ticket=png())
            ).status_code, 302)
        gasto.refresh_from_db()
        self.assertTrue(gasto.miniatura)
        self.assertFalse(gasto.ticket.storage.exists(anterior))

    def test_formulario_rechaza_participantes_duplicados_ajenos_y_ticket_falso(self):
        self.client.force_login(self.miembro)
        casos = [
            ("participantes", {"participantes": [self.m_miembro.pk, self.m_miembro.pk]}),
            ("participantes", {"participantes": [self.m_ajeno.pk]}),
            ("categoria", {"categoria": self.categoria_ajena.pk}),
            ("pagador", {"pagador": self.m_ajeno.pk}),
            ("importe", {"importe": "0"}),
            ("ticket", {"ticket": SimpleUploadedFile("falso.pdf", b"%PDF basura", content_type="application/pdf")}),
            ("ticket", {"ticket": ""}),
        ]
        for campo, cambio in casos:
            with self.subTest(campo=campo):
                datos = self.datos_formulario(ticket=png())
                datos.update(cambio)
                respuesta = self.crear_desde_formulario(datos)
                self.assertIn(campo, respuesta.context["form"].errors)
        self.assertFalse(Gasto.objects.exists())

    def test_formularios_excluyen_cuentas_y_membresias_inactivas(self):
        borrador = self.crear_gasto()
        gestionar_cuenta(self.plataforma, self.miembro.pk, False, "Cuenta desactivada")
        Membresia.objects.filter(pk=self.m_tercero.pk).update(activa=False)
        self.client.force_login(self.admin)
        for ruta in (self.url("nuevo"), self.url("editar", borrador.pk)):
            formulario = self.client.get(ruta).context["form"]
            for campo in ("pagador", "participantes"):
                self.assertEqual(list(formulario.fields[campo].queryset), [self.m_admin])
                for miembro in (self.m_miembro, self.m_tercero):
                    with self.subTest(ruta=ruta, campo=campo, miembro=miembro.pk):
                        valor = miembro.pk if campo == "pagador" else [miembro.pk]
                        datos = self.datos_formulario(participantes=[self.m_admin.pk], ticket=png())
                        datos[campo] = valor
                        datos["envio"] = formulario.initial.get("envio", "")
                        respuesta = self.client.post(ruta, datos)
                        self.assertIn(campo, respuesta.context["form"].errors)
        self.assertEqual(Gasto.objects.count(), 1)

    def test_formulario_guarda_porcentajes_y_montos_exactos(self):
        self.client.force_login(self.admin)
        ids = [self.m_admin.pk, self.m_miembro.pk]
        for tipo, valores, esperado in (
            ("porcentajes", ["60", "40"], [6000, 4000]),
            ("exactos", ["2.01", "97.99"], [201, 9799]),
        ):
            datos = self.datos_formulario(modalidad=tipo, participantes=ids, ticket=png())
            datos.update({f"valor_{id_}": valor for id_, valor in zip(ids, valores)})
            self.assertEqual(self.crear_desde_formulario(datos).status_code, 302)
            gasto = Gasto.objects.get(modalidad=tipo)
            self.assertEqual(
                [gasto.repartos.get(participante_id=id_).importe_centavos for id_ in ids], esperado
            )

    def test_categorias_admin_puede_crear_y_archivar_miembro_recibe_403(self):
        self.client.force_login(self.miembro)
        self.assertEqual(self.client.get(self.url("categorias")).status_code, 403)
        self.assertEqual(self.client.post(self.url("categoria_nueva"), {"nombre": "Internet"}).status_code, 403)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(self.url("categorias")), "Alimentación")
        self.assertEqual(self.client.post(self.url("categoria_nueva"), {
            "nombre": "Internet", "activa": "on",
        }).status_code, 302)
        categoria = Categoria.objects.get(nombre="Internet")
        respuesta = self.client.post(self.url("categoria_nueva"), {"nombre": "internet"})
        self.assertContains(respuesta, "Ya existe una categoría")
        self.assertEqual(self.client.post(self.url("categoria_editar", categoria.pk), {
            "nombre": "Internet",
        }).status_code, 302)
        categoria.refresh_from_db()
        self.assertFalse(categoria.activa)

    def test_busqueda_sin_acentos_y_filtros_combinables_con_paginacion(self):
        base = self.crear_gasto()
        Gasto.objects.bulk_create([
            Gasto(
                descripcion=f"Café {n}", estado="aprobado", modalidad="iguales", organizacion=self.casa,
                categoria=self.categoria, pagador=self.m_admin, autor=self.m_admin,
                fecha=date(2026, 12, 10), importe_centavos=100,
            )
            for n in range(13)
        ])
        self.crear_gasto(descripcion="Café de noviembre", fecha=date(2026, 11, 30))
        self.client.force_login(self.miembro)
        filtros = {
            "q": "cafe", "estado": "aprobado", "categoria": self.categoria.pk,
            "pagador": self.m_admin.pk, "desde": "2026-12-01", "hasta": "2026-12-31",
        }
        respuesta = self.client.get(self.url("lista"), filtros)
        self.assertEqual(respuesta.context["paginator"].count, 13)
        self.assertContains(respuesta, "q=cafe&amp;estado=aprobado")
        self.assertContains(respuesta, "hasta=2026-12-31&amp;page=2")
        segunda = self.client.get(self.url("lista"), {**filtros, "page": 2})
        self.assertEqual(len(segunda.context["gastos"]), 1)
        self.assertNotContains(segunda, str(base.pk))
        por_categoria = self.client.get(self.url("lista"), {"q": "alimentacion"})
        self.assertEqual(por_categoria.context["paginator"].count, 15)
        respuesta = self.client.get(self.url("lista"), {"desde": "2026-12-31", "hasta": "2026-12-01"})
        self.assertIn("hasta", respuesta.context["filtros"].errors)

    def test_listado_sin_consultas_por_fila(self):
        self.client.force_login(self.miembro)
        self.crear_gasto()
        with self.assertNumQueries(7):
            self.assertContains(self.client.get(self.url("lista")), "Café")
        for n in range(4):
            self.crear_gasto(descripcion=f"Gasto {n}")
        with self.assertNumQueries(7):
            self.assertContains(self.client.get(self.url("lista")), "Gasto 3")

    def test_admin_muestra_inlines_y_rechaza_modificacion_directa(self):
        gasto = self.crear_gasto()
        self.client.force_login(self.plataforma)
        url = reverse("admin:gastos_gasto_change", args=[gasto.pk])
        respuesta = self.client.get(url)
        self.assertContains(respuesta, "Repartos")
        self.assertContains(respuesta, "Cambios de estado")
        self.assertEqual(self.client.post(url, {"estado": "aprobado", "importe_centavos": "1"}).status_code, 403)
        gasto.refresh_from_db()
        self.assertEqual(gasto.estado, "borrador")


class PruebasAprobacionConcurrente(TransactionTestCase):
    def test_dos_solicitudes_solo_aprueban_una_vez(self):
        usuario = get_user_model().objects.create_user(username="admin")
        casa = Organizacion.objects.create(nombre="Casa", slug="casa", estado="aprobada")
        miembro = Membresia.objects.create(
            organizacion=casa, usuario=usuario, rol=Membresia.Rol.ADMINISTRADOR
        )
        categoria = Categoria.objects.create(organizacion=casa, nombre="Comida")
        carpeta = self.enterContext(TemporaryDirectory())
        self.enterContext(self.settings(ARCHIVOS_PRIVADOS_ROOT=carpeta))
        gasto = guardar_gasto(
            miembro, categoria_id=categoria.pk, pagador_id=miembro.pk, importe_centavos=100,
            modalidad="iguales", participantes=[(miembro.pk, None)], fecha=date(2026, 12, 10),
            descripcion="Compra", ticket_preparado=preparar_ticket(png()),
        )
        cambiar_estado(miembro, gasto.pk, "enviar", "")
        barrera = Barrier(2)

        def aprobar():
            try:
                barrera.wait(timeout=5)
                cambiar_estado(miembro, gasto.pk, "aprobar", "")
            except ValidationError:
                return False
            finally:
                connections.close_all()
            return True

        with ThreadPoolExecutor(max_workers=2) as ejecutor:
            resultados = list(ejecutor.map(lambda _: aprobar(), range(2)))
        self.assertCountEqual(resultados, [True, False])
        self.assertEqual(gasto.historial.filter(nuevo="aprobado").count(), 1)
