from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import transaction

from gastos.servicios import salir_de_casa
from organizaciones.models import Membresia, Organizacion

from .seed_roommates_demo import CUENTA_REVISORA, NOMBRES, correo_roommate, id_demo


ROLES = Membresia.Rol
GRUPO_PLATAFORMA = "Administradores de plataforma"
IDENTIDADES = {
    "sofia": ("depa-laguna", ROLES.ADMINISTRADOR, "Gutiérrez", None),
    "valeria": ("depa-laguna", ROLES.MIEMBRO, "Martínez", "valeriamtz@gmail.test"),
    "diego": ("depa-laguna", ROLES.MIEMBRO, "Ramírez", "diegosh@gmail.test"),
    "andrea": ("depa-laguna", ROLES.MIEMBRO, "López", "andrealopez@gmail.test"),
    "camila": ("casa-magnolia", ROLES.ADMINISTRADOR, "Torres", "camilatg@gmail.test"),
    "daniel": ("casa-magnolia", ROLES.MIEMBRO, "Herrera", "danielhr@gmail.test"),
    "mariana": ("casa-magnolia", ROLES.MIEMBRO, "Flores", "marianafl@gmail.test"),
}


class Command(BaseCommand):
    help = "Actualiza las identidades de roomies existentes sin enviar correos ni crear usuarios."

    def add_arguments(self, parser):
        parser.add_argument("--correo-plataforma", required=True)
        parser.add_argument("--correo-sofia", required=True)
        parser.add_argument("--verificar", action="store_true", help="Comprueba la actualización y revierte sus cambios.")

    def handle(self, *args, **options):
        plataforma, sofia = self._correos(options)
        salidas = self._actualizar(plataforma, sofia, options["verificar"])
        if options["verificar"]:
            self.stdout.write(f"Comprobación correcta. Cambios revertidos. Salidas previstas de Magnolia: {salidas}.")
        else:
            self.stdout.write(self.style.SUCCESS(f"Identidades comprobadas. Salidas de Magnolia: {salidas}."))

    def _correos(self, options):
        plataforma = options["correo_plataforma"].strip().lower()
        sofia = options["correo_sofia"].strip().lower()
        try:
            validate_email(plataforma)
            validate_email(sofia)
        except ValidationError as error:
            raise CommandError("Proporciona dos correos válidos.") from error
        reservados = {correo_roommate(persona) for persona in IDENTIDADES} | {
            correo for _, _, _, correo in IDENTIDADES.values() if correo
        } | {CUENTA_REVISORA, "demo-plataforma@splithome.test"}
        if plataforma == sofia or {plataforma, sofia} & reservados:
            raise CommandError("Usa dos direcciones distintas de las cuentas ficticias existentes.")
        return plataforma, sofia

    @transaction.atomic
    def _actualizar(self, plataforma, correo_sofia, verificar):
        grupo, casas, usuarios, administrador, direccion_admin = self._contexto(plataforma)
        residentes = self._residentes(casas, usuarios, correo_sofia)
        magnolia = casas["casa-magnolia"]
        # Solo la primera transición del correo de Sofía retira los accesos del seed.
        # Una invitación posterior puede reactivar legítimamente la misma membresía.
        primera_carga = residentes["sofia"][0].email.lower() == correo_roommate("sofia")
        salidas = 0
        if primera_carga:
            salidas += self._retirar(magnolia, residentes["sofia"][0], correo_sofia)
            revisor = usuarios.filter(username="demo-admin", email__iexact=CUENTA_REVISORA).first()
            if revisor is not None:
                salidas += self._retirar(magnolia, revisor, CUENTA_REVISORA)

        self._actualizar_plataforma(administrador, direccion_admin, grupo)
        for persona, datos in residentes.items():
            self._actualizar_residente(persona, *datos)
        if verificar:
            transaction.set_rollback(True)
        return salidas

    def _contexto(self, plataforma):
        grupo = Group.objects.select_for_update().filter(name=GRUPO_PLATAFORMA).first()
        if grupo is None:
            raise CommandError("El grupo de plataforma no existe. Aplica las migraciones primero.")
        casas = {
            casa.slug: casa for casa in Organizacion.objects.select_for_update().filter(
                pk__in=[id_demo("depa-laguna"), id_demo("casa-magnolia")],
                estado=Organizacion.Estado.APROBADA,
            ).order_by("pk")
        }
        if set(casas) != {"depa-laguna", "casa-magnolia"} or casas["depa-laguna"].nombre != "Depa 304":
            raise CommandError("Se requieren Depa 304 y Casa Magnolia de la carga anterior.")

        usuarios = get_user_model().objects.select_for_update()
        administradores = list(usuarios.filter(email__iexact=plataforma).order_by("pk"))
        if len(administradores) != 1 or not administradores[0].is_active:
            raise CommandError("El correo de plataforma debe identificar una sola cuenta activa existente.")
        administrador = administradores[0]
        direccion_admin = self._direccion_libre(administrador, plataforma)
        if not administrador.is_superuser and not (direccion_admin and direccion_admin.verified):
            raise CommandError("Verifica primero el correo de la cuenta existente antes de darle permisos globales.")
        return grupo, casas, usuarios, administrador, direccion_admin

    def _residentes(self, casas, usuarios, correo_sofia, *, incluir_sofia=True):
        residentes = {}
        for persona, (slug, rol, apellido, correo_ficticio) in IDENTIDADES.items():
            if persona == "sofia" and not incluir_sofia:
                continue
            usuario = usuarios.filter(username=f"roomie-{persona}", is_active=True).first()
            destino = correo_ficticio or correo_sofia
            anterior = correo_roommate(persona)
            if usuario is None or usuario.email.lower() not in (anterior, destino) or not casas[slug].membresias.filter(
                usuario=usuario, rol=rol,
            ).exists():
                raise CommandError(f"La cuenta o la membresía original de {NOMBRES[persona]} cambió. Revisa su historial.")
            if usuario.is_staff or usuario.is_superuser or usuario.groups.exists() or usuario.user_permissions.exists():
                raise CommandError(f"La cuenta de {NOMBRES[persona]} tiene privilegios ajenos al escenario. Revísalos primero.")
            direccion = self._direccion_libre(usuario, destino)
            original = self._direccion_libre(usuario, anterior)
            if usuario.email.lower() == anterior and not (original and original.primary and original.verified):
                raise CommandError(f"El correo original de {NOMBRES[persona]} no coincide con la cuenta verificada del seed.")
            if not correo_ficticio and direccion is None and casas[slug].invitaciones.filter(
                correo__iexact=destino, aceptada_en__isnull=False,
            ).exists():
                raise CommandError(
                    f"{destino} ya tiene una invitación aceptada. Identifica la cuenta que la aceptó antes de vincularla."
                )
            residentes[persona] = (usuario, destino, direccion, original, apellido, bool(correo_ficticio))
        return residentes

    def _direccion_libre(self, usuario, correo):
        otros = type(usuario).objects.filter(email__iexact=correo).exclude(pk=usuario.pk).exists()
        direcciones = list(EmailAddress.objects.select_for_update().filter(email__iexact=correo).order_by("pk"))
        if otros or len(direcciones) > 1 or (direcciones and direcciones[0].user_id != usuario.pk):
            raise CommandError(
                f"Conflicto de correo para {correo}. Revisa las cuentas, la verificación y sus membresías antes de vincularlo."
            )
        return direcciones[0] if direcciones else None

    def _retirar(self, casa, usuario, destino):
        membresia = casa.membresias.filter(usuario=usuario, activa=True).first()
        if membresia is None:
            return 0
        correos = {usuario.email, destino, *EmailAddress.objects.filter(user=usuario).values_list("email", flat=True)}
        aceptada = casa.invitaciones.filter(correo__in={correo.lower() for correo in correos}, aceptada_en__isnull=False)
        if membresia.rol != ROLES.MIEMBRO or aceptada.exists():
            raise CommandError(f"La membresía de {usuario.username} en Magnolia tiene cambios o una invitación aceptada.")
        try:
            salir_de_casa(membresia)
        except ValidationError as error:
            raise CommandError(f"No se puede retirar a {usuario.username} de Magnolia. {' '.join(error.messages)}") from error
        return 1

    def _actualizar_plataforma(self, usuario, direccion, grupo):
        if not usuario.is_staff:
            usuario.is_staff = True
            usuario.save(update_fields=["is_staff"])
        if not usuario.groups.filter(pk=grupo.pk).exists():
            usuario.groups.add(grupo)
        if not usuario.is_superuser:
            modelo = usuario._meta.model_name
            permisos = Permission.objects.filter(
                content_type__app_label=usuario._meta.app_label, content_type__model=modelo,
                codename__in=[f"{accion}_{modelo}" for accion in ("view", "add", "change", "delete")],
            ).exclude(pk__in=usuario.user_permissions.values("pk"))
            usuario.user_permissions.add(*permisos)
        if direccion is None:
            EmailAddress.objects.create(
                user=usuario, email=usuario.email, verified=False,
                primary=not EmailAddress.objects.filter(user=usuario, primary=True).exists(),
            )

    def _actualizar_residente(self, persona, usuario, destino, direccion, original, apellido, ficticio):
        if direccion is None and ficticio and original is None:
            raise CommandError(f"Falta el correo original verificado de {NOMBRES[persona]}.")
        if direccion is None and ficticio:
            direccion = original
            direccion.email = destino
            direccion.save(update_fields=["email"])
        if direccion is None:
            direccion = EmailAddress.objects.create(user=usuario, email=destino, verified=False)
        if not direccion.primary:
            EmailAddress.objects.filter(user=usuario, primary=True).update(primary=False)
            direccion.primary = True
            direccion.save(update_fields=["primary"])
        cambios = {"email": destino, "first_name": NOMBRES[persona], "last_name": apellido}
        campos = [campo for campo, valor in cambios.items() if getattr(usuario, campo) != valor]
        for campo in campos:
            setattr(usuario, campo, cambios[campo])
        if campos:
            usuario.save(update_fields=campos)
