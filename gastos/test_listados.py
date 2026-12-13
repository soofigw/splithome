from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from organizaciones.models import Membresia, Organizacion
from organizaciones.servicios import emitir_invitacion

from .models import Categoria, EventoStripe, Liquidacion
from .tests import BaseGastos


class PruebasConsultasListados(BaseGastos):
    def verificar_listas(self, recorridos):
        for ruta, consultas in recorridos:
            with self.subTest(ruta=ruta):
                with self.assertNumQueries(consultas):
                    respuesta = self.client.get(ruta)
                    self.assertEqual(respuesta.status_code, 200)
                    if respuesta.streaming:
                        b"".join(respuesta.streaming_content)

    def test_listados_consultan_lo_mismo_al_agregar_filas(self):
        gasto = self.crear_gasto()
        self.aprobar(gasto)
        pago = {
            "organizacion": self.casa, "deudor": self.m_miembro, "acreedor": self.m_admin,
            "importe_centavos": 100, "estado": "fallida",
        }
        Liquidacion.objects.create(**pago)
        self.client.force_login(self.admin)
        recorridos = (
            (reverse("organizaciones:lista"), 3),
            (reverse("organizaciones:integrantes", args=[self.casa.slug]), 4),
            (self.url("categorias"), 4), (self.url("saldos"), 4),
            (self.url("liquidaciones"), 7), (self.url("detalle", gasto.pk), 6),
            (self.url("exportar") + "?anio=2026", 4),
        )
        self.verificar_listas(recorridos)
        for numero in range(4):
            nombre = f"cuenta-{numero}"
            usuario = get_user_model().objects.create_user(username=nombre, email=f"{nombre}@example.test")
            Membresia.objects.create(organizacion=self.casa, usuario=usuario, rol="miembro")
            casa = Organizacion.objects.create(nombre=nombre, slug=nombre, estado="aprobada")
            Membresia.objects.create(organizacion=casa, usuario=self.admin, rol="administrador")
            Categoria.objects.create(organizacion=self.casa, nombre=nombre)
            Liquidacion.objects.create(**pago)
            self.crear_gasto(descripcion=nombre)
        self.verificar_listas(recorridos)

    def test_listados_de_admin_mantienen_su_presupuesto_al_crecer(self):
        self.client.force_login(self.plataforma)

        def agregar(numero):
            self.crear_gasto(descripcion=f"Compra {numero}")
            casa = Organizacion.objects.create(nombre=f"Casa {numero}", slug=f"casa-{numero}", estado="aprobada")
            Membresia.objects.create(organizacion=casa, usuario=self.admin, rol="administrador")
            Categoria.objects.create(organizacion=casa, nombre="Alimentación")
            emitir_invitacion(casa, self.admin, f"invitado-{numero}@example.test", "miembro")
            pago = Liquidacion.objects.create(
                organizacion=self.casa, deudor=self.m_miembro, acreedor=self.m_admin,
                estado="fallida", importe_centavos=100,
            )
            EventoStripe.objects.create(liquidacion=pago, identificador=f"evt_fixture_{numero}", tipo="checkout.test")

        agregar(0)
        recorridos = []
        for modelo in (
            "organizaciones_organizacion", "organizaciones_membresia", "organizaciones_invitacion",
            "gastos_categoria", "gastos_gasto", "gastos_reparto", "gastos_cambioestadogasto",
            "gastos_liquidacion", "gastos_eventostripe",
        ):
            ruta = reverse(f"admin:{modelo}_changelist")
            with CaptureQueriesContext(connection) as consultas:
                self.assertEqual(self.client.get(ruta).status_code, 200)
            recorridos.append((ruta, len(consultas)))
        for numero in range(1, 5):
            agregar(numero)
        self.verificar_listas(recorridos)
