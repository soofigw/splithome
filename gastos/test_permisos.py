from unittest.mock import patch

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import override_settings
from django.urls import reverse

from organizaciones.models import Membresia
from organizaciones.servicios import emitir_invitacion

from .liquidaciones import opciones_de_pago
from .models import Gasto, Liquidacion
from .tests import BaseGastos


class PruebasMatrizPermisos(BaseGastos):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.operador = get_user_model().objects.create_user(
            username="operador", email="operador@example.test", is_staff=True,
        )
        cls.operador.groups.add(Group.objects.get(name="Administradores de plataforma"))

    def comprobar_matriz(self, rutas):
        actores = (
            ("anónimo", None), ("administrador de casa", self.admin),
            ("miembro autor", self.miembro), ("otro integrante", self.tercero),
            ("otra casa", self.ajeno), ("plataforma", self.operador),
        )
        for indice, (rol, cuenta) in enumerate(actores):
            self.client.logout()
            if cuenta:
                self.client.force_login(cuenta)
            for metodo, ruta, datos, esperados in rutas:
                with self.subTest(rol=rol, metodo=metodo, ruta=ruta):
                    respuesta = getattr(self.client, metodo)(ruta, datos)
                    self.assertEqual(respuesta.status_code, esperados[indice])
                    if respuesta.streaming:
                        b"".join(respuesta.streaming_content)

    def test_matriz_de_vistas_y_post_de_gastos(self):
        gasto = self.crear_gasto(self.m_miembro)
        casa = self.casa.slug
        casa_visible = (302, 200, 200, 200, 404, 404)
        solo_admin = (302, 200, 403, 403, 404, 404)
        publico_autenticado = (302, 200, 200, 200, 200, 200)
        edicion_borrador = (302, 403, 200, 403, 404, 404)
        Liquidacion.objects.create(
            organizacion=self.casa, deudor=self.m_miembro, acreedor=self.m_admin,
            importe_centavos=100, metodo="manual", estado="pendiente",
        )  # El POST de salida queda bloqueado para todos los integrantes durante la prueba.
        rutas = [
            ("get", reverse(f"organizaciones:{nombre}", args=[casa]), {}, acceso)
            for nombre, acceso in (
                ("detalle", casa_visible), ("integrantes", casa_visible), ("invitar", solo_admin),
            )
        ]
        rutas += [
            ("get", reverse(f"organizaciones:{nombre}"), {}, publico_autenticado)
            for nombre in ("lista", "registrar")
        ]
        rutas += [
            ("post", reverse("organizaciones:registrar"), {}, publico_autenticado),
            ("post", reverse("organizaciones:invitar", args=[casa]), {}, solo_admin),
        ]
        rutas += [
            ("get", self.url(nombre), {}, casa_visible)
            for nombre in ("lista", "exportar", "nuevo", "saldos", "liquidaciones", "salir")
        ]
        rutas += [
            ("get", self.url(nombre, gasto.pk), {}, casa_visible)
            for nombre in ("detalle", "ticket", "miniatura")
        ]
        rutas += [
            ("get", self.url("categorias"), {}, solo_admin),
            ("get", self.url("editar", gasto.pk), {}, edicion_borrador),
            ("post", self.url("editar", gasto.pk), {}, edicion_borrador),
            ("post", self.url("nuevo"), {}, casa_visible),
            ("post", self.url("salir"), {}, casa_visible),
            ("post", self.url("estado", gasto.pk, "aprobar"), {}, (302, 400, 403, 403, 404, 404)),
            ("post", self.url("estado", gasto.pk, "desconocida"), {}, (302, 400, 400, 400, 404, 404)),
        ]
        for metodo in ("get", "post"):
            rutas += [
                (metodo, self.url("categoria_nueva"), {}, solo_admin),
                (metodo, self.url("categoria_editar", self.categoria.pk), {}, solo_admin),
            ]
        self.comprobar_matriz(rutas)
        gasto.refresh_from_db()
        self.assertEqual(gasto.estado, Gasto.Estado.BORRADOR)
        self.assertEqual(gasto.historial.count(), 1)

    @override_settings(STRIPE_SECRET_KEY="", STRIPE_WEBHOOK_SECRET="")
    def test_matriz_de_liquidaciones_y_propietarios_de_objetos(self):
        gasto = self.crear_gasto(importe_centavos=2000, participantes=[(self.m_miembro.pk, None)])
        self.aprobar(gasto)
        propuesta, = opciones_de_pago(self.casa)
        liquidacion = Liquidacion.objects.create(
            organizacion=self.casa, deudor=self.m_miembro, acreedor=self.m_admin,
            importe_centavos=2000, estado="fallida",
        )
        con_deudor = (302, 403, 302, 403, 404, 404)
        con_acreedor = (302, 302, 403, 403, 404, 404)
        with patch("gastos.liquidaciones.crear_sesion") as proveedor:
            self.comprobar_matriz([
                ("get", self.url("retorno_pago", liquidacion.pk), {}, (302, 403, 200, 403, 404, 404)),
                ("post", self.url("continuar_pago", liquidacion.pk), {}, con_deudor),
                ("post", self.url("iniciar_pago"), {"propuesta": propuesta.token, "metodo": "card"}, con_deudor),
                ("post", self.url("resolver_ajuste", liquidacion.pk, "confirmar"), {}, con_acreedor),
                ("post", self.url("resolver_ajuste", liquidacion.pk, "cancelar"), {}, (302, 302, 302, 403, 404, 404)),
            ])
        proveedor.assert_not_called()
        self.client.force_login(self.ajeno)
        for nombre, metodo, argumentos in (
            ("retorno_pago", "get", [liquidacion.pk]),
            ("continuar_pago", "post", [liquidacion.pk]),
            ("resolver_ajuste", "post", [liquidacion.pk, "confirmar"]),
            ("estado", "post", [gasto.pk, "anular"]),
            ("categoria_editar", "post", [self.categoria.pk]),
        ):
            self.assertEqual(getattr(self.client, metodo)(self.url(nombre, *argumentos, casa=self.otra)).status_code, 404)
        self.assertEqual(Liquidacion.objects.count(), 1)

    def test_matriz_de_invitacion_y_administracion(self):
        EmailAddress.objects.create(user=self.ajeno, email=self.ajeno.email, verified=True, primary=True)
        token = emitir_invitacion(self.casa, self.admin, self.ajeno.email, Membresia.Rol.MIEMBRO)
        aceptar = reverse("organizaciones:aceptar", args=[token])
        organizaciones_admin = reverse("admin:organizaciones_organizacion_changelist")
        objetivo = {"action": "aprobar_organizaciones", "_selected_action": str(self.casa.pk)}
        rutas = [
            ("get", aceptar, {}, (302, 403, 403, 403, 200, 403)),
            ("post", aceptar, {}, (302, 403, 403, 403, 302, 403)),
            ("get", organizaciones_admin, {}, (302, 302, 302, 302, 302, 200)),
            ("post", organizaciones_admin, objetivo, (302, 302, 302, 302, 302, 302)),
        ]
        for modelo in (
            "organizaciones_membresia", "organizaciones_invitacion", "gastos_categoria", "gastos_gasto",
            "gastos_reparto", "gastos_cambioestadogasto", "gastos_liquidacion", "gastos_eventostripe",
        ):
            rutas.append(("get", reverse(f"admin:{modelo}_changelist"), {}, (302, 302, 302, 302, 302, 403)))
        self.comprobar_matriz(rutas)
