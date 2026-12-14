import csv
from datetime import date
from decimal import Decimal
from io import StringIO

from django.urls import reverse

from .models import Categoria, Gasto, Liquidacion
from .tests import BaseGastos


class PruebasDashboard(BaseGastos):
    def url_resumen(self, casa=None):
        return reverse("organizaciones:detalle", args=[(casa or self.casa).slug])

    def test_agregaciones_por_periodo_omiten_pendientes_y_casas_ajenas(self):
        self.aprobar(self.crear_gasto(importe_centavos=300))
        self.aprobar(self.crear_gasto(importe_centavos=600, fecha=date(2026, 11, 30)))
        self.crear_gasto(importe_centavos=900, descripcion="Borrador visible")
        ajeno = self.crear_gasto(
            self.m_ajeno, pagador_id=self.m_ajeno.pk, categoria_id=self.categoria_ajena.pk,
            participantes=[(self.m_ajeno.pk, None)], descripcion="Privado de otra casa",
        )
        Gasto.objects.filter(pk=ajeno.pk).update(estado=Gasto.Estado.APROBADO)
        Liquidacion.objects.create(
            organizacion=self.casa, deudor=self.m_miembro, acreedor=self.m_admin,
            importe_centavos=100, estado=Liquidacion.Estado.PENDIENTE,
        )
        self.client.force_login(self.miembro)
        respuesta = self.client.get(self.url_resumen(), {"anio": 2026, "mes": 12})
        indicador = respuesta.context["resumen"]
        self.assertEqual(indicador["total"], 300)
        self.assertEqual(indicador["registrados"], 1)
        self.assertEqual(indicador["integrantes"], 3)
        self.assertEqual(indicador["pendientes"], 1)
        self.assertEqual(indicador["debo"], 300)
        self.assertEqual(indicador["por_categoria"][0]["total"], 300)
        self.assertEqual([fila["total"] for fila in indicador["tendencia"]][-2:], [600, 300])
        miembros = {m.pk: (m.pagado, m.asignado) for m in indicador["por_integrante"]}
        self.assertEqual(miembros[self.m_admin.pk], (300, 100))
        self.assertEqual(miembros[self.m_miembro.pk], (0, 100))
        self.assertEqual(sum(p.importe_centavos for p in indicador["propuestas"]), 600)
        self.assertContains(respuesta, "Borrador visible")
        self.assertNotContains(respuesta, "Privado de otra casa")
        anual = self.client.get(self.url_resumen(), {"anio": 2026})
        self.assertEqual(anual.context["resumen"]["total"], 900)
        otro_anio = self.client.get(self.url_resumen(), {"anio": 2025})
        self.assertEqual(otro_anio.context["resumen"]["total"], 0)

    def test_filtros_invalidos_y_casas_ajenas(self):
        self.assertEqual(self.client.get(self.url_resumen()).status_code, 302)
        self.client.force_login(self.miembro)
        self.assertEqual(self.client.get(self.url_resumen(self.otra)).status_code, 404)
        self.assertEqual(self.client.get(self.url("exportar", casa=self.otra)).status_code, 404)
        respuesta = self.client.get(self.url_resumen(), {"anio": 2026, "mes": 13})
        self.assertIsNone(respuesta.context["resumen"])
        self.assertTrue(respuesta.context["filtro"].errors)
        self.assertEqual(self.client.get(self.url("exportar"), {"anio": 9999}).status_code, 400)

    def test_exporta_utf8_bom_filas_del_mes_y_neutraliza_formulas(self):
        categoria = Categoria.objects.create(organizacion=self.casa, nombre="@prueba")
        self.crear_gasto(categoria_id=categoria.pk, descripcion=" =SUM(1,2)", importe_centavos=12345)
        self.crear_gasto(fecha=date(2026, 11, 30), descripcion="Fuera del periodo")
        self.crear_gasto(
            self.m_ajeno, pagador_id=self.m_ajeno.pk, categoria_id=self.categoria_ajena.pk,
            participantes=[(self.m_ajeno.pk, None)], descripcion="Ajeno",
        )
        self.assertEqual(self.client.get(self.url("exportar")).status_code, 302)
        self.client.force_login(self.miembro)
        respuesta = self.client.get(self.url("exportar"), {"anio": 2026, "mes": 12})
        datos = b"".join(respuesta.streaming_content)
        self.assertTrue(datos.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(respuesta["Cache-Control"], "private, no-store")
        self.assertIn("gastos-centro-2026-12.csv", respuesta["Content-Disposition"])
        encabezado, fila = list(csv.reader(StringIO(datos.decode("utf-8-sig"))))
        self.assertEqual(encabezado, ["Fecha", "Descripción", "Categoría", "Pagador", "Importe MXN", "Estado", "Modalidad"])
        self.assertEqual(fila, [
            "2026-12-10", "' =SUM(1,2)", "'@prueba", self.admin.email, "123.45", "Borrador", "Partes iguales"
        ])

    def test_dashboard_consultas_constantes_al_crecer_gastos(self):
        self.client.force_login(self.miembro)
        filtro = {"anio": 2026}
        self.aprobar(self.crear_gasto())
        with self.assertNumQueries(9):
            self.assertContains(self.client.get(self.url_resumen(), filtro), "Evolución mensual")
        for indice in range(4):
            self.aprobar(self.crear_gasto(descripcion=f"Compra adicional {indice}"))
        with self.assertNumQueries(9):
            self.assertContains(self.client.get(self.url_resumen(), filtro), "Compra adicional 3")

    def test_distribucion_personal_compara_importes_del_periodo_y_excluye_liquidaciones(self):
        self.aprobar(self.crear_gasto(importe_centavos=300))
        Liquidacion.objects.create(
            organizacion=self.casa, deudor=self.m_miembro, acreedor=self.m_admin,
            importe_centavos=50, estado=Liquidacion.Estado.CONFIRMADA,
        )
        self.client.force_login(self.miembro)
        respuesta = self.client.get(self.url_resumen(), {"anio": 2026, "mes": 12})
        resumen = respuesta.context["resumen"]
        diferencias = {fila.pk: fila.diferencia for fila in resumen["por_integrante"]}
        self.assertEqual(diferencias, {self.m_admin.pk: 200, self.m_miembro.pk: -100, self.m_tercero.pk: -100})
        self.assertEqual(resumen["totales_integrantes"], {"pagado": 300, "asignado": 300, "diferencia": 0, "saldo": 0})
        self.assertEqual(resumen["debo"], 50)
        self.assertContains(respuesta, "Distribución de gastos por integrante")
        self.assertContains(respuesta, "No incluye liquidaciones")
        self.assertContains(respuesta, "−$1.00")
        self.assertContains(respuesta, "+$2.00")

    def test_saldo_vigente_compensa_el_periodo_con_gastos_anteriores_y_pagos_confirmados(self):
        self.aprobar(self.crear_gasto(importe_centavos=300))
        self.aprobar(self.crear_gasto(
            importe_centavos=400, fecha=date(2026, 11, 30),
            pagador_id=self.m_miembro.pk, participantes=[(self.m_admin.pk, None)],
        ))
        Liquidacion.objects.create(
            organizacion=self.casa, deudor=self.m_tercero, acreedor=self.m_miembro,
            importe_centavos=100, estado=Liquidacion.Estado.CONFIRMADA,
        )
        Liquidacion.objects.create(
            organizacion=self.casa, deudor=self.m_admin, acreedor=self.m_miembro,
            importe_centavos=75, estado=Liquidacion.Estado.PENDIENTE,
        )
        self.client.force_login(self.miembro)
        with self.assertNumQueries(9):
            respuesta = self.client.get(self.url_resumen(), {"anio": 2026, "mes": 12})
        miembros = {fila.pk: (fila.diferencia, fila.saldo) for fila in respuesta.context["resumen"]["por_integrante"]}
        self.assertEqual(miembros, {
            self.m_admin.pk: (200, -200), self.m_miembro.pk: (-100, 200), self.m_tercero.pk: (-100, 0),
        })
        self.assertContains(respuesta, "Diferencia del periodo")
        self.assertContains(respuesta, "Saldo vigente")
        self.assertContains(respuesta, "Al corriente", count=1)
        self.assertContains(respuesta, "Gastos aprobados de diciembre de 2026", count=2)

    def test_etiqueta_anual_del_periodo_en_ambas_secciones_sin_gastos(self):
        self.client.force_login(self.miembro)
        respuesta = self.client.get(self.url_resumen(), {"anio": 2025})
        self.assertContains(respuesta, "Gastos aprobados de todo 2025", count=2)
        self.assertContains(respuesta, "Sin gastos aprobados")

    def test_dona_reparte_el_porcentaje_total_y_distingue_supermercado_de_comidas(self):
        for nombre in ("Supermercado", "Comidas compartidas", "Servicios"):
            categoria = Categoria.objects.create(organizacion=self.casa, nombre=nombre)
            self.aprobar(self.crear_gasto(categoria_id=categoria.pk, importe_centavos=100))
        self.crear_gasto(importe_centavos=450)
        self.client.force_login(self.miembro)
        with self.assertNumQueries(9):
            respuesta = self.client.get(self.url_resumen(), {"anio": 2026, "mes": 12})
        resumen = respuesta.context["resumen"]
        filas = resumen["por_categoria"]
        self.assertEqual(resumen["total"], 300)
        self.assertEqual([fila["porcentaje"] for fila in filas], list(map(Decimal, ("33.34", "33.33", "33.33"))))
        self.assertEqual(filas[-1]["fin"], 100)
        self.assertContains(respuesta, "conic-gradient(")
        self.assertContains(respuesta, "33.34%")
        self.assertContains(respuesta, "icons-interior.svg#basket")
        self.assertContains(respuesta, "icons-interior.svg#comida")

    def test_dona_muestra_estado_vacio_sin_dividir_por_cero(self):
        self.client.force_login(self.miembro)
        respuesta = self.client.get(self.url_resumen(), {"anio": 2026, "mes": 12})
        self.assertEqual(respuesta.context["resumen"]["por_categoria"], [])
        self.assertContains(respuesta, "Sin gastos aprobados")
        self.assertNotContains(respuesta, "conic-gradient(")
