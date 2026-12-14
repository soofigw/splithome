from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase
from django.urls import reverse

from organizaciones.models import Membresia, Organizacion
from organizaciones.permisos import GRUPO_PLATAFORMA


class PruebasPerfil(TestCase):
    @classmethod
    def setUpTestData(cls):
        usuarios = get_user_model().objects
        cls.persona = usuarios.create_user(
            "andrea", email="andrea@example.test", password="Clave-segura-2918",
            first_name="Andrea", last_name="García",
        )
        cls.otra = usuarios.create_user("otra", email="otra@example.test", first_name="Marta")
        cls.plataforma = usuarios.create_user("admin", email="admin@example.test", is_staff=True)
        cls.plataforma.groups.add(Group.objects.get(name=GRUPO_PLATAFORMA))

    def test_perfil_protegido_y_actualizacion_no_admite_campos_ajenos(self):
        ruta = reverse("cuentas:perfil")
        self.assertRedirects(self.client.get(ruta), f"{reverse('account_login')}?next={ruta}")
        self.client.force_login(self.persona)
        casa = Organizacion.objects.create(slug="casa", nombre="Casa")
        membresia = Membresia.objects.create(organizacion=casa, usuario=self.persona, rol=Membresia.Rol.MIEMBRO)
        password_actual = self.persona.password

        respuesta = self.client.post(ruta, {
            "first_name": " Lucía ", "last_name": " Lira ", "email": "cambio@example.test",
            "username": "nuevo", "password": "nuevo-password", "is_staff": "on", "is_superuser": "on",
            "is_active": "", "id": self.otra.pk, "user_permissions": "1", "groups": "1",
        })
        self.assertRedirects(respuesta, ruta)
        self.persona.refresh_from_db()
        self.otra.refresh_from_db()
        membresia.refresh_from_db()
        self.assertEqual(self.persona.get_full_name(), "Lucía Lira")
        self.assertEqual(self.otra.first_name, "Marta")
        self.assertEqual((self.persona.username, self.persona.email), ("andrea", "andrea@example.test"))
        self.assertEqual(self.persona.password, password_actual)
        self.assertFalse(self.persona.is_staff or self.persona.is_superuser)
        self.assertTrue(self.persona.is_active)
        self.assertFalse(self.persona.user_permissions.exists() or self.persona.groups.exists())
        self.assertEqual((membresia.usuario_id, membresia.rol), (self.persona.pk, Membresia.Rol.MIEMBRO))
        self.assertContains(self.client.get(ruta), "Lucía Lira")

    def test_perfil_comprueba_el_correo_de_acceso_y_requiere_csrf(self):
        EmailAddress.objects.create(user=self.persona, email="alterno@example.test", verified=True)
        direccion = EmailAddress.objects.create(user=self.persona, email=self.persona.email, primary=True)
        SocialAccount.objects.create(user=self.persona, provider="github", uid="cuenta-de-prueba")
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.persona)
        ruta = reverse("cuentas:perfil")
        respuesta = cliente.get(ruta)
        self.assertContains(respuesta, "Correo pendiente de verificación")
        self.assertContains(respuesta, self.persona.email)
        self.assertContains(respuesta, "GitHub")
        self.assertContains(respuesta, reverse("account_change_password"))
        self.assertNotContains(respuesta, "Continuar con Google")
        self.assertIn("no-store", respuesta["Cache-Control"])
        self.assertEqual(cliente.post(ruta, {"first_name": "Sin token"}).status_code, 403)

        direccion.verified = True
        direccion.save(update_fields=["verified"])
        self.assertContains(cliente.get(ruta), "Correo verificado")
        token = cliente.cookies["csrftoken"].value
        respuesta = cliente.post(ruta, {"first_name": "A" * 151, "csrfmiddlewaretoken": token})
        self.assertIn("first_name", respuesta.context["form"].errors)
        self.persona.refresh_from_db()
        self.assertEqual(self.persona.first_name, "Andrea")
        self.assertRedirects(cliente.post(ruta, {"csrfmiddlewaretoken": token}), ruta)
        self.assertContains(cliente.get(ruta), self.persona.email)
        self.persona.refresh_from_db()
        self.assertEqual(self.persona.get_full_name(), "")

    def test_administrador_encuentra_su_perfil_sin_cambiar_privilegios_o_portada(self):
        self.client.force_login(self.plataforma)
        ruta = reverse("cuentas:perfil")
        panel = reverse("plataforma:inicio")
        self.assertContains(self.client.get(panel), ruta)
        self.assertNotContains(self.client.get(reverse("inicio")), ruta)
        self.assertRedirects(self.client.post(ruta, {"first_name": "María", "last_name": "Soto"}), ruta)
        self.plataforma.refresh_from_db()
        self.assertEqual(self.plataforma.get_full_name(), "María Soto")
        self.assertTrue(self.plataforma.has_perm("organizaciones.aprobar_organizacion"))
        self.assertEqual(self.client.get(panel).status_code, 200)
