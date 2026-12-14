import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connections, transaction
from django.http import Http404
from django.test import Client, RequestFactory, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from .mixins import OrganizacionMixin
from .models import Invitacion, Membresia, Organizacion
from .servicios import aceptar_invitacion, emitir_invitacion
from .views import VistaOrganizaciones


def crear_usuario(nombre, **atributos):
    correo = f"{nombre}@ejemplo.mx"
    usuario = get_user_model().objects.create_user(username=nombre, email=correo, **atributos)
    EmailAddress.objects.create(user=usuario, email=correo, verified=True, primary=True)
    return usuario


def crear_casa(slug, usuario):
    casa = Organizacion.objects.create(
        nombre=slug, slug=slug, estado=Organizacion.Estado.APROBADA
    )
    Membresia.objects.create(organizacion=casa, usuario=usuario, rol=Membresia.Rol.ADMINISTRADOR)
    return casa


class PruebasOrganizaciones(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin_casa = crear_usuario("admin-casa")
        cls.miembro = crear_usuario("miembro")
        cls.ajeno = crear_usuario("ajeno")
        cls.plataforma = crear_usuario("plataforma", is_staff=True)
        cls.plataforma.groups.add(Group.objects.get(name="Administradores de plataforma"))
        cls.casa = crear_casa("casa-centro", cls.admin_casa)
        cls.otra_casa = crear_casa("casa-sur", cls.miembro)
        cls.membresia = Membresia.objects.create(
            organizacion=cls.casa, usuario=cls.miembro, rol=Membresia.Rol.MIEMBRO
        )

    def detalle(self, casa):
        return reverse("organizaciones:detalle", args=[casa.slug])

    def invitar(self, casa):
        return reverse("organizaciones:invitar", args=[casa.slug])

    def test_vistas_protegidas_redirigen_al_anonimo(self):
        for url in [
            reverse("organizaciones:lista"), reverse("organizaciones:registrar"),
            self.detalle(self.casa), self.invitar(self.casa),
            reverse("organizaciones:aceptar", args=["invalido"]),
        ]:
            for metodo in (self.client.get, self.client.post):
                with self.subTest(url=url, metodo=metodo.__name__):
                    respuesta = metodo(url)
                    self.assertRedirects(
                        respuesta, f"{reverse('account_login')}?next={url}",
                        fetch_redirect_response=False,
                    )

    def test_registro_crea_casa_pendiente_y_membresia_en_servidor(self):
        self.client.force_login(self.miembro)
        url = reverse("organizaciones:registrar")
        self.assertContains(self.client.get(url), "Registrar casa")
        respuesta = self.client.post(url, {
            "nombre": "Casa Luna", "slug": "Casa-Luna", "estado": "aprobada",
            "rol": "miembro", "usuario": self.ajeno.pk,
        })
        self.assertRedirects(respuesta, reverse("organizaciones:lista"))
        casa = Organizacion.objects.get(slug="casa-luna")
        self.assertEqual(casa.estado, Organizacion.Estado.PENDIENTE)
        self.assertEqual(casa.membresias.get(usuario=self.miembro).rol, Membresia.Rol.ADMINISTRADOR)
        self.assertContains(self.client.get(reverse("organizaciones:lista")), "Pendiente de aprobación")
        self.assertEqual(self.client.get(self.detalle(casa)).status_code, 404)
        self.assertEqual(self.client.post(self.invitar(casa)).status_code, 404)

    def test_registro_rechaza_slug_duplicado_incluso_con_mayusculas(self):
        self.client.force_login(self.ajeno)
        respuesta = self.client.post(
            reverse("organizaciones:registrar"), {"nombre": "Otra", "slug": "CASA-CENTRO"}
        )
        self.assertTrue(respuesta.context["form"].errors["slug"])
        self.assertEqual(Organizacion.objects.count(), 2)

    def test_roles_distintos_y_selector_sin_datos_ajenos(self):
        self.client.force_login(self.miembro)
        respuesta = self.client.get(reverse("organizaciones:lista"))
        for casa in (self.casa, self.otra_casa):
            self.assertContains(respuesta, self.detalle(casa))
        respuesta = self.client.get(self.detalle(self.casa))
        self.assertContains(respuesta, "Miembro")
        self.assertNotContains(respuesta, self.invitar(self.casa))
        self.assertNotContains(respuesta, self.ajeno.email)
        self.assertContains(self.client.get(self.detalle(self.otra_casa)), self.invitar(self.otra_casa))
        self.assertEqual(self.client.get(self.invitar(self.otra_casa)).status_code, 200)
        self.assertEqual(self.client.get(self.invitar(self.casa)).status_code, 403)
        self.assertEqual(self.client.post(self.invitar(self.casa), {
            "correo": self.ajeno.email, "rol": "miembro",
        }).status_code, 403)
        self.assertFalse(Invitacion.objects.exists())

    def test_casa_ajena_devuelve_404_incluso_para_plataforma(self):
        for usuario in (self.ajeno, self.plataforma, self.admin_casa):
            self.client.force_login(usuario)
            self.assertEqual(self.client.get(self.detalle(self.otra_casa)).status_code, 404)
            self.assertEqual(self.client.post(self.invitar(self.otra_casa)).status_code, 404)

    def test_membresia_inactiva_oculta_casa_y_rechaza_acceso(self):
        Membresia.objects.filter(pk=self.membresia.pk).update(activa=False)
        self.client.force_login(self.miembro)
        self.assertNotContains(self.client.get(reverse("organizaciones:lista")), self.detalle(self.casa))
        self.assertEqual(self.client.get(self.detalle(self.casa)).status_code, 404)

    def test_membresia_unica_en_base_de_datos(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Membresia.objects.create(
                organizacion=self.casa, usuario=self.miembro, rol=Membresia.Rol.ADMINISTRADOR
            )

    def test_selector_consulta_una_vez_las_casas_y_roles(self):
        vista = VistaOrganizaciones()
        vista.request = RequestFactory().get("/casas/")
        vista.request.user = self.miembro
        with self.assertNumQueries(1):
            casas = [m.organizacion.nombre for m in vista.get_queryset()]
        self.assertEqual(casas, ["casa-centro", "casa-sur"])

    def test_objeto_privado_de_otra_casa_devuelve_404_con_slug_propio(self):
        alcance = OrganizacionMixin()
        alcance.organizacion = self.otra_casa
        with self.assertRaises(Http404):
            alcance.objeto_de_organizacion(Membresia.objects.all(), pk=self.membresia.pk)

    def test_aprobacion_admin_con_permiso_propio(self):
        casa = Organizacion.objects.create(nombre="Pendiente", slug="pendiente")
        Membresia.objects.create(organizacion=casa, usuario=self.ajeno, rol=Membresia.Rol.ADMINISTRADOR)
        url = reverse("admin:organizaciones_organizacion_changelist")
        self.client.force_login(self.plataforma)
        self.assertContains(self.client.get(reverse("inicio")), "Aprobar casas")
        self.assertContains(self.client.get(url), "aprobar_organizaciones")
        respuesta = self.client.post(url, {"action": "aprobar_organizaciones", "_selected_action": casa.pk})
        self.assertRedirects(respuesta, url)
        casa.refresh_from_db()
        self.assertEqual(casa.estado, Organizacion.Estado.APROBADA)
        self.client.force_login(self.ajeno)
        self.assertEqual(self.client.get(self.detalle(casa)).status_code, 200)

    def test_staff_sin_permiso_no_puede_aprobar_aunque_tenga_vista(self):
        casa = Organizacion.objects.create(nombre="Pendiente", slug="pendiente")
        staff = crear_usuario("staff", is_staff=True)
        staff.user_permissions.add(Permission.objects.get(codename="view_organizacion"))
        self.client.force_login(staff)
        url = reverse("admin:organizaciones_organizacion_changelist")
        self.assertNotContains(self.client.get(reverse("inicio")), "Aprobar casas")
        self.assertNotContains(self.client.get(url), "aprobar_organizaciones")
        self.client.post(url, {"action": "aprobar_organizaciones", "_selected_action": casa.pk})
        casa.refresh_from_db()
        self.assertEqual(casa.estado, Organizacion.Estado.PENDIENTE)


class PruebasInvitaciones(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin_casa = crear_usuario("admin")
        cls.invitada = crear_usuario("invitada")
        cls.otra_persona = crear_usuario("otra")
        cls.casa = crear_casa("casa-norte", cls.admin_casa)

    def enviar(self, correo=None, rol=Membresia.Rol.MIEMBRO):
        self.client.force_login(self.admin_casa)
        return self.client.post(reverse("organizaciones:invitar", args=[self.casa.slug]), {
            "correo": correo or self.invitada.email, "rol": rol,
        })

    def enlace(self):
        return re.search(r"http://testserver(/invitaciones/\S+/)", mail.outbox[-1].body)[1]

    def test_correo_multipart_get_no_consume_post_asigna_rol_y_repeticion_falla(self):
        self.assertEqual(self.enviar(self.invitada.email.upper(), Membresia.Rol.ADMINISTRADOR).status_code, 302)
        url = self.enlace()
        invitacion = Invitacion.objects.get()
        self.assertEqual(mail.outbox[0].to, [self.invitada.email])
        self.assertIn(url, mail.outbox[0].alternatives[0].content)
        self.assertEqual(mail.outbox[0].alternatives[0].mimetype, "text/html")
        self.assertNotEqual(invitacion.hash_token, url.split("/")[-2])
        self.client.force_login(self.invitada)
        respuesta = self.client.get(url)
        self.assertContains(respuesta, "Aceptar invitación")
        self.assertEqual(respuesta["Referrer-Policy"], "strict-origin")
        self.assertIn("no-store", respuesta["Cache-Control"])
        invitacion.refresh_from_db()
        self.assertIsNone(invitacion.aceptada_en)
        self.assertFalse(self.casa.membresias.filter(usuario=self.invitada).exists())
        self.assertRedirects(self.client.post(url), reverse("organizaciones:detalle", args=[self.casa.slug]))
        self.assertEqual(self.casa.membresias.get(usuario=self.invitada).rol, Membresia.Rol.ADMINISTRADOR)
        self.assertEqual(self.client.post(url).status_code, 410)
        self.assertEqual(self.casa.membresias.filter(usuario=self.invitada).count(), 1)

    def test_csrf_requerido_y_login_conserva_direccion(self):
        self.enviar()
        url = self.enlace()
        cliente = Client(enforce_csrf_checks=True)
        self.assertRedirects(
            cliente.get(url), f"{reverse('account_login')}?next={url}", fetch_redirect_response=False
        )
        cliente.force_login(self.invitada)
        self.assertEqual(cliente.post(url).status_code, 403)
        self.assertIsNone(Invitacion.objects.get().aceptada_en)

    def test_persona_nueva_puede_registrarse_verificar_correo_y_aceptar(self):
        cache.clear()
        correo = "nueva@ejemplo.mx"
        self.enviar(correo)
        invitacion = self.enlace()
        self.client.logout()
        ingreso = self.client.get(invitacion, follow=True)
        self.assertContains(ingreso, reverse("account_signup"))
        registro = reverse("account_signup")
        respuesta = self.client.post(registro, {
            "email": correo, "password1": "Demostracion-segura-2026",
            "password2": "Demostracion-segura-2026",
        })
        self.assertRedirects(respuesta, reverse("account_email_verification_sent"))
        confirmacion = re.search(r"http://testserver(\S+)", mail.outbox[-1].body)[1]
        self.assertEqual(self.client.post(confirmacion).status_code, 302)
        self.assertContains(self.client.get(invitacion), "Aceptar invitación")
        self.assertEqual(self.client.post(invitacion).status_code, 302)
        self.assertTrue(self.casa.membresias.filter(usuario__email=correo).exists())

    def test_correo_incorrecto_o_sin_validar_devuelve_403_y_no_consume(self):
        self.enviar()
        url = self.enlace()
        self.client.force_login(self.otra_persona)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url).status_code, 403)
        EmailAddress.objects.filter(user=self.invitada).update(verified=False)
        self.client.force_login(self.invitada)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.assertIsNone(Invitacion.objects.get().aceptada_en)

    def test_vencimiento_exacto_invalida_enlace(self):
        self.enviar()
        vence = timezone.now()
        Invitacion.objects.update(vence_en=vence)
        self.client.force_login(self.invitada)
        with patch("organizaciones.models.timezone.now", return_value=vence):
            self.assertEqual(self.client.get(self.enlace()).status_code, 410)
            self.assertEqual(self.client.post(self.enlace()).status_code, 410)
        self.assertFalse(self.casa.membresias.filter(usuario=self.invitada).exists())

    def test_reenvio_invalida_token_y_solo_conserva_una_invitacion_abierta(self):
        self.enviar()
        anterior = self.enlace()
        self.enviar(rol=Membresia.Rol.ADMINISTRADOR)
        nuevo = self.enlace()
        self.assertNotEqual(anterior, nuevo)
        self.assertEqual(Invitacion.objects.count(), 1)
        self.client.force_login(self.invitada)
        self.assertEqual(self.client.post(anterior).status_code, 404)
        self.assertEqual(self.client.post(nuevo).status_code, 302)
        self.assertEqual(self.casa.membresias.get(usuario=self.invitada).rol, Membresia.Rol.ADMINISTRADOR)

    def test_fallo_de_correo_se_informa_y_permite_reintentar(self):
        with patch("organizaciones.views.EmailMultiAlternatives.send", side_effect=OSError):
            with self.assertLogs("organizaciones.views", level="WARNING"):
                respuesta = self.enviar()
        self.assertContains(respuesta, "No pudimos enviar")
        self.assertEqual(self.enviar().status_code, 302)
        self.assertEqual(Invitacion.objects.count(), 1)

    def test_rechaza_rol_invalido_e_invitacion_a_miembro_activo(self):
        self.assertContains(self.enviar(rol="plataforma"), "opción válida")
        self.assertContains(self.enviar(correo=self.admin_casa.email), "miembro activo")
        self.assertFalse(Invitacion.objects.exists())

    def test_enlace_invalido_devuelve_404(self):
        self.client.force_login(self.invitada)
        url = reverse("organizaciones:aceptar", args=["token-invalido"])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url).status_code, 404)


class PruebasInvitacionesConcurrentes(TransactionTestCase):
    def test_un_solo_consumo_con_dos_solicitudes(self):
        admin = crear_usuario("admin")
        invitada = crear_usuario("invitada")
        casa = crear_casa("casa", admin)
        token = emitir_invitacion(casa, admin, invitada.email, Membresia.Rol.MIEMBRO)
        barrera = Barrier(2)

        def aceptar():
            try:
                barrera.wait(timeout=5)
                aceptar_invitacion(token, invitada)
            except ValidationError:
                return False
            finally:
                connections.close_all()
            return True

        with ThreadPoolExecutor(max_workers=2) as ejecutor:
            resultados = list(ejecutor.map(lambda _: aceptar(), range(2)))
        self.assertCountEqual(resultados, [False, True])
        self.assertEqual(casa.membresias.filter(usuario=invitada).count(), 1)
