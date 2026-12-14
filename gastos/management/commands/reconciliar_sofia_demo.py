from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount
from django.contrib.admin.models import LogEntry
from django.core.management.base import CommandError
from django.db import transaction
from django.db.models import Q

from gastos.models import CambioEstadoGasto, Gasto, Liquidacion, Reparto
from gastos.saldos import membresias_con_saldo
from organizaciones.models import Invitacion, Membresia

from .actualizar_identidades_demo import Command as ActualizarIdentidades
from .seed_roommates_demo import CUENTA_REVISORA, correo_roommate


USUARIO_SEED = "roomie-sofia"
USUARIO_LOCAL = "sofia-depa304"
CORREO_SEED = correo_roommate("sofia")
REFERENCIAS = (
    (Gasto, "autor", "organizacion"),
    (Gasto, "pagador", "organizacion"),
    (Reparto, "participante", "gasto__organizacion"),
    (CambioEstadoGasto, "actor", "gasto__organizacion"),
    (Liquidacion, "deudor", "organizacion"),
    (Liquidacion, "acreedor", "organizacion"),
)


class Command(ActualizarIdentidades):
    help = "Reconcilia el historial de la administradora de Depa 304 con su cuenta real."

    def add_arguments(self, parser):
        super().add_arguments(parser)
        parser.add_argument(
            "--adoptar-local", action="store_true",
            help="Retira el alias del seed en una instalación local que ya asignó el correo real a esa misma cuenta.",
        )

    def handle(self, *args, **options):
        plataforma, sofia = self._correos(options)
        resultado = self._reconciliar(plataforma, sofia, options["adoptar_local"], options["verificar"])
        prefijo = "Verificación completada. Cambios revertidos." if options["verificar"] else "Reconciliación completada."
        self.stdout.write(f"{prefijo} {resultado}")

    @transaction.atomic
    def _reconciliar(self, plataforma, correo, adoptar_local, verificar):
        grupo, casas, usuarios, administrador, direccion_admin = self._contexto(plataforma)
        if administrador.membresias.filter(activa=True).exists():
            raise CommandError("La cuenta de plataforma tiene una membresía activa. Revisa su salida antes del cambio.")
        depa, magnolia = casas["depa-laguna"], casas["casa-magnolia"]
        candidatas = list(usuarios.filter(email__iexact=correo).order_by("pk"))
        if len(candidatas) != 1 or not candidatas[0].is_active:
            raise CommandError("El correo de Sofía debe identificar una sola cuenta activa existente.")
        real = candidatas[0]
        origen = usuarios.filter(username=USUARIO_SEED).first()
        direccion = self._direccion_libre(real, correo)
        local = (origen is None and real.username == USUARIO_LOCAL) or (origen == real and adoptar_local)
        if not direccion or (not direccion.verified and not local):
            raise CommandError("La cuenta real de Sofía debe tener su correo verificado antes de la reconciliación.")
        self._validar_usuario_normal(real)
        residentes = self._residentes(casas, usuarios, correo, incluir_sofia=False)
        legado = depa.membresias.select_for_update().filter(usuario=origen).first() if origen else None
        destino = depa.membresias.select_for_update().filter(usuario=real).first()

        if legado is None:
            if not destino or not destino.activa or destino.rol != Membresia.Rol.ADMINISTRADOR or (origen and origen.is_active):
                raise CommandError("No se encontró la membresía original ni una reconciliación previa válida.")
            resultado = "La cuenta de Sofía ya administra Depa 304."
        else:
            if not legado.activa or legado.rol != Membresia.Rol.ADMINISTRADOR:
                raise CommandError("La membresía original de Sofía dejó de ser la administración activa de Depa 304.")
            if Liquidacion.objects.filter(organizacion=depa, estado__in=Liquidacion.ESTADOS_ABIERTOS).exists():
                raise CommandError("Depa 304 tiene una liquidación abierta. Espera a que termine antes de reconciliar.")
            if origen == real:
                if not adoptar_local:
                    raise CommandError("Usa --adoptar-local solo en la instalación donde la cuenta del seed ya tiene este correo.")
                resultado = self._adoptar_local(usuarios, real)
            else:
                self._validar_usuario_normal(origen)
                if origen.email.lower() != CORREO_SEED:
                    raise CommandError("La dirección de la cuenta de origen ya no corresponde a la del seed.")
                if origen.membresias.filter(activa=True).exclude(organizacion__in=[depa, magnolia]).exists():
                    raise CommandError("La cuenta ficticia tiene una membresía activa fuera de los escenarios de roomies.")
                # La invitación real a Depa 304 pertenece al destino, que conserva su membresía si ya existe.
                self._retirar(magnolia, origen, CORREO_SEED)
                resultado = self._trasladar(depa, legado, destino, real)
                self._retirar_cuenta(origen)

            revisor = usuarios.filter(username="demo-admin", email__iexact=CUENTA_REVISORA).first()
            if revisor is not None:
                self._retirar(magnolia, revisor, CUENTA_REVISORA)

        self._actualizar_plataforma(administrador, direccion_admin, grupo)
        for persona, datos in residentes.items():
            self._actualizar_residente(persona, *datos)
        if verificar:
            transaction.set_rollback(True)
        return resultado

    def _validar_usuario_normal(self, usuario):
        if usuario.is_staff or usuario.is_superuser or usuario.groups.exists() or usuario.user_permissions.exists():
            raise CommandError("Una cuenta de Sofía tiene permisos globales. Revisa sus privilegios antes de reconciliar.")

    def _adoptar_local(self, usuarios, real):
        if usuarios.filter(username__iexact=USUARIO_LOCAL).exclude(pk=real.pk).exists():
            raise CommandError("El nombre de usuario local para la cuenta de Sofía ya está ocupado.")
        alias = self._direccion_libre(real, CORREO_SEED)
        if alias is None or alias.primary:
            raise CommandError("El alias secundario del seed no coincide con la preparación local anterior.")
        alias.delete()
        real.username = USUARIO_LOCAL
        real.save(update_fields=["username"])
        return "Se retiró el alias ficticio. La membresía y la verificación real se conservaron."

    def _trasladar(self, depa, legado, destino, real):
        saldos = dict(membresias_con_saldo(depa).values_list("pk", "saldo"))
        referencias = [modelo.objects.filter(**{campo: legado}) for modelo, campo, _ in REFERENCIAS]
        for filas, (_, _, alcance) in zip(referencias, REFERENCIAS, strict=True):
            if filas.exclude(**{alcance: depa}).exists():
                raise CommandError("Hay una referencia de esa membresía fuera de Depa 304. Revisa el historial.")
        if destino is None:
            legado.usuario = real
            legado.save(update_fields=["usuario"])
        else:
            self._validar_unificacion(legado, destino)
            for filas, (_, campo, _) in zip(referencias, REFERENCIAS, strict=True):
                filas.update(**{campo: destino})
            saldos[destino.pk] += saldos.pop(legado.pk)
            legado.delete()
            destino.rol = Membresia.Rol.ADMINISTRADOR
            destino.activa = True
            destino.save(update_fields=["rol", "activa"])
        if saldos != dict(membresias_con_saldo(depa).values_list("pk", "saldo")):
            raise CommandError("El traslado cambió los saldos esperados. Se revirtió toda la operación.")
        return "Se vinculó el historial financiero a la cuenta real de Sofía."

    def _validar_unificacion(self, legado, destino):
        gastos_destino = Reparto.objects.filter(participante=destino).values("gasto_id")
        if Reparto.objects.filter(participante=legado, gasto_id__in=gastos_destino).exists():
            raise CommandError("Ambas Sofías aparecen en el reparto del mismo gasto. Revisa ese reparto antes de unificar.")
        if Liquidacion.objects.filter(
            Q(deudor=legado, acreedor=destino) | Q(deudor=destino, acreedor=legado),
        ).exists():
            raise CommandError("Hay una liquidación entre ambas Sofías. Se requiere una revisión de ese historial.")

    def _retirar_cuenta(self, usuario):
        direcciones = EmailAddress.objects.filter(user=usuario)
        conservar = (
            usuario.membresias.exists()
            or Invitacion.objects.filter(enviada_por=usuario).exists()
            or LogEntry.objects.filter(user=usuario).exists()
            or SocialAccount.objects.filter(user=usuario).exists()
            or direcciones.exclude(email__iexact=CORREO_SEED).exists()
        )
        if conservar:
            usuario.is_active = False
            usuario.set_unusable_password()
            usuario.save(update_fields=["is_active", "password"])
        else:
            usuario.delete()
