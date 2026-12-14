import logging
import re
from io import StringIO
from unittest.mock import patch

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import Invitacion, Membresia, Organizacion


HOST = "splithome.test"
ORIGEN = f"https://{HOST}"
PASSWORD = "Prueba-aislada-validacion-CSRF-42!"


@override_settings(
    DEBUG=False,
    ALLOWED_HOSTS=[HOST],
    CSRF_TRUSTED_ORIGINS=[ORIGEN],
    SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
    SECURE_SSL_REDIRECT=True,
    CSRF_COOKIE_SECURE=True,
    SESSION_COOKIE_SECURE=True,
)
class PruebasInvitacionHTTPS(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_user(username="admin", email="admin@example.test")
        cls.casa = Organizacion.objects.create(nombre="Casa", slug="casa", estado="aprobada")
        Membresia.objects.create(organizacion=cls.casa, usuario=cls.admin, rol="administrador")

    def setUp(self):
        cache.clear()

    def cliente_https(self):
        # Gunicorn recibe HTTP. Nginx le transmite el origen HTTPS.
        return Client(enforce_csrf_checks=True, HTTP_HOST=HOST, HTTP_X_FORWARDED_PROTO="https")

    def token(self, respuesta):
        self.assertEqual(respuesta.status_code, 200)
        coincidencia = re.search(rb'name="csrfmiddlewaretoken" value="([^"]+)"', respuesta.content)
        self.assertIsNotNone(coincidencia)
        return coincidencia[1].decode()

    def post_formulario(self, cliente, ruta, datos):
        pagina = cliente.get(ruta)
        return cliente.post(
            ruta, {**datos, "csrfmiddlewaretoken": self.token(pagina)}, HTTP_ORIGIN=ORIGEN
        )

    def invitar(self, correo):
        emisor = self.cliente_https()
        emisor.force_login(self.admin)
        respuesta = self.post_formulario(emisor, reverse("organizaciones:invitar", args=[self.casa.slug]), {
            "correo": correo, "rol": "miembro",
        })
        self.assertEqual(respuesta.status_code, 302)
        return re.search(re.escape(ORIGEN) + r"(/invitaciones/[^\s]+)", mail.outbox[-1].body)[1]

    def test_registro_verificacion_rotation_y_aceptacion_del_enlace_https(self):
        correo = "invitada@example.test"
        enlace = self.invitar(correo)
        visitante = self.cliente_https()

        portada = visitante.get(reverse("inicio"))
        self.assertEqual(portada.status_code, 200)
        self.assertEqual(visitante.get(reverse("inicio")).content, portada.content)
        self.assertNotIn("csrftoken", visitante.cookies)
        self.assertNotContains(portada, "csrfmiddlewaretoken")

        redireccion = visitante.get(enlace)
        self.assertEqual(redireccion.status_code, 302)
        self.assertIn("no-store", redireccion["Cache-Control"])
        self.assertIn(reverse("account_login"), redireccion.url)

        registro = self.post_formulario(visitante, reverse("account_signup"), {
            "email": correo, "password1": PASSWORD, "password2": PASSWORD, "next": enlace,
        })
        self.assertEqual(registro.status_code, 302)
        confirmacion = re.search(re.escape(ORIGEN) + r"(/cuentas/[^\s]+)", mail.outbox[-1].body)[1]
        pagina_confirmacion = visitante.get(confirmacion)
        anterior = visitante.cookies["csrftoken"].value
        comprobar = visitante.post(confirmacion, {
            "csrfmiddlewaretoken": self.token(pagina_confirmacion), "next": enlace,
        }, HTTP_ORIGIN=ORIGEN)
        self.assertEqual(comprobar.status_code, 302)
        self.assertNotEqual(visitante.cookies["csrftoken"].value, anterior)
        self.assertTrue(visitante.cookies["csrftoken"]["secure"])
        self.assertTrue(visitante.cookies["sessionid"]["secure"])

        pagina = visitante.get(enlace)
        self.assertEqual(pagina["Referrer-Policy"], "strict-origin")
        self.assertIn("no-store", pagina["Cache-Control"])
        self.assertTrue(pagina.wsgi_request.is_secure())
        datos = {"csrfmiddlewaretoken": self.token(pagina)}
        rechazado = visitante.post(enlace, datos, HTTP_ORIGIN="null")
        self.assertEqual(rechazado.status_code, 403)
        self.assertIsNone(Invitacion.objects.get().aceptada_en)
        # El formulario en Chrome envía el origen con strict-origin.
        aceptada = visitante.post(enlace, datos, HTTP_ORIGIN=ORIGEN)
        self.assertRedirects(aceptada, reverse("organizaciones:detalle", args=[self.casa.slug]),
                             fetch_redirect_response=False)
        self.assertTrue(Membresia.objects.filter(organizacion=self.casa, usuario__email=correo).exists())
        self.assertIsNotNone(Invitacion.objects.get().aceptada_en)

    def test_inicio_de_sesion_rota_el_token_y_el_formulario_obtiene_uno_nuevo(self):
        usuario = get_user_model().objects.create_user(
            username="invitado", email="invitado@example.test", password=PASSWORD
        )
        EmailAddress.objects.create(user=usuario, email=usuario.email, verified=True, primary=True)
        enlace = self.invitar(usuario.email)
        visitante = self.cliente_https()
        ingreso = visitante.get(enlace, follow=True)
        token_anterior = self.token(ingreso)
        cookie_anterior = visitante.cookies["csrftoken"].value
        resultado = visitante.post(reverse("account_login"), {
            "login": usuario.email, "password": PASSWORD, "next": enlace,
            "csrfmiddlewaretoken": token_anterior,
        }, HTTP_ORIGIN=ORIGEN)
        self.assertEqual(resultado.status_code, 302)
        self.assertNotEqual(visitante.cookies["csrftoken"].value, cookie_anterior)
        self.assertEqual(visitante.post(enlace, {
            "csrfmiddlewaretoken": token_anterior,
        }, HTTP_ORIGIN=ORIGEN).status_code, 403)
        self.assertIsNone(Invitacion.objects.get().aceptada_en)

        pagina = visitante.get(enlace)
        self.assertEqual(pagina["Referrer-Policy"], "strict-origin")
        # En HTTPS, Django también acepta el Referer del origen si el navegador omite Origin.
        aceptada = visitante.post(enlace, {
            "csrfmiddlewaretoken": self.token(pagina),
        }, HTTP_REFERER=f"{ORIGEN}/")
        self.assertEqual(aceptada.status_code, 302)
        self.assertTrue(Membresia.objects.filter(organizacion=self.casa, usuario=usuario).exists())

    def test_autenticacion_y_formularios_protegidos_declaran_no_store(self):
        cliente = self.cliente_https()
        for nombre in ("account_login", "account_signup", "account_reset_password"):
            with self.subTest(nombre=nombre):
                respuesta = cliente.get(reverse(nombre))
                self.token(respuesta)
                self.assertIn("no-store", respuesta["Cache-Control"])
                self.assertEqual(respuesta["Referrer-Policy"], "strict-origin")
        cliente.force_login(self.admin)
        for nombre in ("gastos:nuevo", "organizaciones:invitar", "gastos:salir"):
            respuesta = cliente.get(reverse(nombre, args=[self.casa.slug]))
            self.token(respuesta)
            self.assertIn("no-store", respuesta["Cache-Control"])
        self.assertIn("no-store", cliente.get(reverse("organizaciones:registrar")).headers["Cache-Control"])

    def test_registro_de_rechazo_en_stderr_sin_token_ni_origen(self):
        enlace = self.invitar("otra@example.test")
        cliente = self.cliente_https()
        salida = StringIO()
        handler = logging.getLogger("django.security.csrf").handlers[0]
        with patch.object(handler, "stream", salida):
            respuesta = cliente.post(enlace, {}, HTTP_ORIGIN="null")
            self.assertEqual(respuesta.status_code, 403)
            respuesta = cliente.post(enlace, {}, HTTP_ORIGIN="https://ajeno.example.test")
            self.assertEqual(respuesta.status_code, 403)
            respuesta = cliente.post(enlace, {}, HTTP_ORIGIN=ORIGEN)
            self.assertEqual(respuesta.status_code, 403)
        registro = salida.getvalue()
        self.assertIn("motivo=origen_nulo", registro)
        self.assertIn("motivo=origen_no_confiable", registro)
        self.assertIn("motivo=cookie_ausente", registro)
        self.assertNotIn(enlace, registro)
        self.assertNotIn("ajeno.example.test", registro)
