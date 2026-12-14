from django.contrib.auth import get_user_model
from django.urls import reverse

from organizaciones.models import Membresia, Organizacion

from .templatetags.identidades import iniciales, nombre_persona, tono_persona
from .tests import BaseGastos


class PruebasPresentacion(BaseGastos):
    def test_editar_perfil_actualiza_los_nombres_en_pantallas_con_historial(self):
        gasto = self.crear_gasto(
            self.m_miembro, pagador_id=self.m_miembro.pk,
            participantes=[(self.m_miembro.pk, None), (self.m_tercero.pk, None)],
        )
        self.aprobar(gasto, self.m_miembro)
        self.client.force_login(self.miembro)
        perfil = reverse("cuentas:perfil")
        self.assertRedirects(self.client.post(perfil, {"first_name": "Valeria", "last_name": "Martínez"}), perfil)
        for ruta in (
            reverse("organizaciones:integrantes", args=[self.casa.slug]),
            reverse("organizaciones:detalle", args=[self.casa.slug]) + "?anio=2026",
            self.url("lista"), self.url("detalle", gasto.pk), self.url("saldos"), self.url("liquidaciones"),
        ):
            with self.subTest(ruta=ruta):
                respuesta = self.client.get(ruta)
                # El nombre debe estar en el contenido, además del menú de la sesión.
                self.assertGreaterEqual(respuesta.content.decode().count("Valeria Martínez"), 2)
        gasto.refresh_from_db()
        self.assertEqual(gasto.pagador_id, self.m_miembro.pk)
        self.assertTrue(gasto.repartos.filter(participante=self.m_miembro).exists())
        self.assertTrue(gasto.historial.filter(actor=self.m_miembro).exists())

    def test_selector_muestra_un_solo_enlace_de_registro_con_cualquier_cantidad_de_casas(self):
        persona = get_user_model().objects.create_user("sin-casas")
        self.client.force_login(persona)
        for numero in range(4):
            with self.subTest(casas=numero):
                respuesta = self.client.get(reverse("organizaciones:lista"))
                self.assertContains(respuesta, f'href="{reverse("organizaciones:registrar")}"', count=1)
                self.assertContains(respuesta, 'class="casa-tarjeta"', count=numero)
                self.assertContains(respuesta, "Registrar otra casa" if numero else "Registrar una casa")
            if numero < 3:
                casa = Organizacion.objects.create(
                    nombre=f"Casa {numero}", slug=f"casa-{numero}", estado=Organizacion.Estado.APROBADA,
                )
                casa.membresias.create(usuario=persona, rol=Membresia.Rol.MIEMBRO)

    def test_selector_calcula_saldo_y_limita_avatares_sin_datos_de_casas_cerradas(self):
        gasto = self.crear_gasto(importe_centavos=3800, participantes=[(self.m_miembro.pk, None)])
        self.aprobar(gasto)
        usuario = get_user_model()
        for numero in range(4):
            persona = usuario.objects.create_user(f"vecino-{numero}")
            self.casa.membresias.create(usuario=persona, rol=Membresia.Rol.MIEMBRO)
        inactiva = usuario.objects.create_user("oculta", is_active=False, first_name="Perfil oculto")
        self.casa.membresias.create(usuario=inactiva, rol=Membresia.Rol.MIEMBRO)
        privadas = []
        for estado in (Organizacion.Estado.PENDIENTE, Organizacion.Estado.SUSPENDIDA, Organizacion.Estado.ARCHIVADA):
            casa = Organizacion.objects.create(nombre=f"Casa {estado}", slug=estado, estado=estado)
            privadas.append(casa)
            casa.membresias.create(usuario=self.miembro, rol=Membresia.Rol.MIEMBRO)
            casa.membresias.create(usuario=usuario.objects.create_user(f"privado-{estado}"), rol=Membresia.Rol.ADMINISTRADOR)

        self.client.force_login(self.miembro)
        with self.assertNumQueries(4):
            respuesta = self.client.get(reverse("organizaciones:lista"))
            tarjetas = {m.organizacion_id: m for m in respuesta.context["membresias"]}
            principal = tarjetas[self.casa.pk]
            self.assertEqual(principal.saldo_personal, -3800)
            self.assertEqual(principal.total_integrantes, 7)
            self.assertEqual(len(principal.organizacion.avatares_selector), 4)
            self.assertNotIn(self.otra.pk, tarjetas)
            for casa in privadas:
                tarjeta = tarjetas[casa.pk]
                self.assertIsNone(tarjeta.saldo_personal)
                self.assertIsNone(tarjeta.total_integrantes)
                self.assertEqual(tarjeta.organizacion.avatares_selector, [])
        self.assertContains(respuesta, "−$38.00")
        self.assertNotContains(respuesta, "Perfil oculto")
        self.assertNotContains(respuesta, "privado-")

    def test_nombre_iniciales_y_tono_se_reutilizan_en_diferentes_vistas(self):
        self.miembro.first_name = "Valeria"
        self.miembro.last_name = "Martínez"
        self.miembro.save(update_fields=["first_name", "last_name"])
        self.assertEqual(nombre_persona(self.miembro), "Valeria Martínez")
        self.assertEqual(iniciales(self.miembro), "VM")
        self.assertEqual(nombre_persona(self.tercero), self.tercero.email)
        self.assertEqual(iniciales(self.tercero), "T")
        tono = tono_persona(self.miembro)
        self.miembro.first_name = "Valeria María"
        self.assertEqual(tono_persona(self.miembro), tono)

        self.client.force_login(self.miembro)
        for ruta in (self.url("saldos"), reverse("organizaciones:integrantes", args=[self.casa.slug])):
            with self.subTest(ruta=ruta):
                respuesta = self.client.get(ruta)
                self.assertContains(respuesta, "Valeria Martínez")
                self.assertContains(respuesta, f'<span class="avatar-persona tono-{tono}" aria-hidden="true">VM</span>', html=True)

    def test_portada_conserva_recursos_y_menu_originales(self):
        for usuario in (None, self.miembro):
            with self.subTest(usuario=usuario):
                if usuario:
                    self.client.force_login(usuario)
                respuesta = self.client.get(reverse("inicio"))
                self.assertContains(respuesta, "Cuentas claras.")
                self.assertContains(respuesta, "Mejor convivencia.")
                self.assertContains(respuesta, "js/nieve.js")
                self.assertNotContains(respuesta, "css/interior.css")
                self.assertNotContains(respuesta, "avatar-persona")
