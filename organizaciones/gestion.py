from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone

from gastos.models import Categoria, Gasto, Liquidacion
from gastos.saldos import membresias_con_saldo, reservas_vigentes
from gastos.servicios import bloquear_casa

from .models import MEMBRESIA_HABILITADA, AccionAdministrativa, Membresia, Organizacion, SolicitudCierre
from .permisos import administra_plataforma, bloquear_plataforma, exigir_plataforma


Estado = Organizacion.Estado
Cierre = SolicitudCierre.Estado
TRANSICIONES = {
    "aprobar": (Estado.PENDIENTE, Estado.APROBADA),
    "rechazar": (Estado.PENDIENTE, Estado.RECHAZADA),
    "suspender": (Estado.APROBADA, Estado.SUSPENDIDA),
    "reactivar": (Estado.SUSPENDIDA, Estado.APROBADA),
}


def _motivo(texto):
    motivo = texto.strip()
    if not motivo or len(motivo) > 500:
        raise ValidationError("Indica un motivo de entre 1 y 500 caracteres.")
    return motivo


def _auditar(actor, accion, motivo, *, casa=None, cuenta=None):
    AccionAdministrativa.objects.create(
        actor=actor, accion=accion, motivo=motivo, organizacion=casa, cuenta=cuenta,
        casa_id_original=casa.pk if casa else None, casa_nombre=casa.nombre if casa else "",
    )


def _casa_bloqueada(casa_id):
    return get_object_or_404(Organizacion.objects.select_for_update(), pk=casa_id)


def _admin_casa(membresia):
    casa, actor = bloquear_casa(membresia)
    if actor.rol != Membresia.Rol.ADMINISTRADOR:
        raise PermissionDenied
    return casa, actor


def _validar_sin_pagos(casa):
    if reservas_vigentes(casa).exists():
        raise ValidationError("La casa tiene una liquidación abierta. Espera a que termine.")


def _validar_cierre(casa):
    if casa.estado not in (Estado.APROBADA, Estado.SUSPENDIDA):
        raise ValidationError("Solo se puede cerrar una casa activa o suspendida.")
    _validar_sin_pagos(casa)
    if membresias_con_saldo(casa).exclude(saldo=0).exists():
        raise ValidationError("Todos los saldos deben quedar en cero antes del cierre.")
    if Gasto.objects.filter(
        organizacion=casa, estado__in=[Gasto.Estado.BORRADOR, Gasto.Estado.REVISION, Gasto.Estado.DEVUELTO],
    ).exists():
        raise ValidationError("Resuelve los gastos pendientes antes del cierre.")
    if casa.invitaciones.filter(aceptada_en__isnull=True, vence_en__gt=timezone.now()).exists():
        raise ValidationError("La casa tiene invitaciones vigentes. Espera a que se acepten o venzan.")


def permite_eliminar(casa):
    return (
        not Gasto.objects.filter(organizacion=casa).exists()
        and not Liquidacion.objects.filter(organizacion=casa).exists()
        and not Categoria.objects.filter(organizacion=casa).exists()
        and not casa.invitaciones.exists()
        and casa.membresias.count() == 1
        and casa.membresias.filter(activa=True, rol=Membresia.Rol.ADMINISTRADOR).exists()
    )


@transaction.atomic
def moderar_casa(actor, casa_id, accion, motivo):
    bloquear_plataforma()
    exigir_plataforma(get_user_model().objects.get(pk=actor.pk))
    motivo = _motivo(motivo)
    casa = _casa_bloqueada(casa_id)
    transicion = TRANSICIONES.get(accion)
    if not transicion or transicion[0] != casa.estado:
        raise ValidationError("La acción ya no corresponde al estado de la casa.")
    if accion == "suspender":
        _validar_sin_pagos(casa)
    casa.estado = transicion[1]
    casa.save(update_fields=["estado"])
    _auditar(actor, accion, motivo, casa=casa)


@transaction.atomic
def configurar_casa(membresia, nombre, descripcion):
    casa, actor = _admin_casa(membresia)
    casa.nombre, casa.descripcion = nombre, descripcion
    casa.save(update_fields=["nombre", "descripcion"])
    _auditar(actor.usuario, "configurar", "Actualización de datos generales.", casa=casa)


@transaction.atomic
def transferir_casa(membresia, destino_id):
    bloquear_plataforma()
    casa, actor = _admin_casa(membresia)
    destino = get_object_or_404(casa.membresias.select_related("usuario"), pk=destino_id)
    if destino.pk == actor.pk or not destino.activa or not destino.usuario.is_active:
        raise ValidationError("Selecciona a otra persona activa de la casa.")
    destino.rol = Membresia.Rol.ADMINISTRADOR
    destino.save(update_fields=["rol"])
    actor.rol = Membresia.Rol.MIEMBRO
    actor.save(update_fields=["rol"])
    _auditar(actor.usuario, "transferir", "Transferencia de la administración.", casa=casa, cuenta=destino.usuario)


def _crear_cierre(casa, actor, motivo):
    _validar_cierre(casa)
    if casa.cierres.filter(estado=Cierre.PENDIENTE).exists():
        raise ValidationError("Ya existe una solicitud de cierre pendiente.")
    solicitud = SolicitudCierre.objects.create(
        organizacion=casa, casa_id_original=casa.pk, casa_nombre=casa.nombre,
        solicitada_por=actor, motivo=_motivo(motivo),
    )
    _auditar(actor, "solicitar_cierre", solicitud.motivo, casa=casa)
    return solicitud


@transaction.atomic
def solicitar_cierre(membresia, motivo):
    casa, actor = _admin_casa(membresia)
    return _crear_cierre(casa, actor.usuario, motivo)


@transaction.atomic
def cancelar_cierre(membresia, solicitud_id, motivo):
    casa, actor = _admin_casa(membresia)
    solicitud = get_object_or_404(casa.cierres, pk=solicitud_id)
    _resolver(solicitud, actor.usuario, Cierre.CANCELADA, motivo)
    _auditar(actor.usuario, "cancelar_cierre", solicitud.resolucion, casa=casa)


def _resolver(solicitud, actor, estado, motivo):
    if solicitud.estado != Cierre.PENDIENTE:
        raise ValidationError("La solicitud ya fue resuelta.")
    solicitud.estado = estado
    solicitud.resolucion = _motivo(motivo)
    solicitud.resuelta_por = actor
    solicitud.resuelta_en = timezone.now()
    solicitud.save(update_fields=["estado", "resolucion", "resuelta_por", "resuelta_en"])


@transaction.atomic
def resolver_cierre(actor, casa_id, solicitud_id, accion, motivo, confirmacion=""):
    bloquear_plataforma()
    exigir_plataforma(get_user_model().objects.get(pk=actor.pk))
    casa = _casa_bloqueada(casa_id)
    motivo = _motivo(motivo)
    if accion not in {"archivar", "eliminar", "rechazar_cierre"}:
        raise ValidationError("Selecciona una resolución válida.")
    if solicitud_id is None:
        if accion == "rechazar_cierre":
            raise ValidationError("Selecciona una solicitud para rechazarla.")
        solicitud = _crear_cierre(casa, actor, motivo)
    else:
        solicitud = get_object_or_404(casa.cierres, pk=solicitud_id)

    if accion == "rechazar_cierre":
        _resolver(solicitud, actor, Cierre.RECHAZADA, motivo)
        _auditar(actor, accion, motivo, casa=casa)
        return

    _validar_cierre(casa)
    if accion == "eliminar" and (confirmacion != casa.slug or not permite_eliminar(casa)):
        raise ValidationError("Para eliminar, confirma el identificador exacto de una casa vacía y sin referencias.")
    _resolver(solicitud, actor, Cierre.APROBADA, motivo)
    _auditar(actor, accion, motivo, casa=casa)
    if accion == "archivar":
        casa.estado = Estado.ARCHIVADA
        casa.save(update_fields=["estado"])
    else:
        casa.membresias.all().delete()
        casa.delete()


@transaction.atomic
def gestionar_cuenta(actor, cuenta_id, activa, motivo):
    bloquear_plataforma()
    usuarios = get_user_model().objects
    exigir_plataforma(usuarios.get(pk=actor.pk))
    motivo = _motivo(motivo)
    casas = Organizacion.objects.select_for_update().filter(
        pk__in=Membresia.objects.filter(usuario_id=cuenta_id, activa=True).values("organizacion_id"),
    ).order_by("pk")
    casas = list(casas)
    cuenta = get_object_or_404(usuarios.select_for_update(), pk=cuenta_id)
    if cuenta.is_active == activa:
        raise ValidationError("La cuenta ya tiene ese estado.")
    if not activa:
        if cuenta.pk == actor.pk:
            raise ValidationError("No puedes desactivar tu propia cuenta.")
        if administra_plataforma(cuenta) and not any(
            administra_plataforma(otra)
            for otra in usuarios.filter(is_active=True, is_staff=True).exclude(pk=cuenta.pk)
        ):
            raise ValidationError("La plataforma debe conservar una cuenta administradora activa.")
        for casa in casas:
            admins = casa.membresias.filter(MEMBRESIA_HABILITADA, rol=Membresia.Rol.ADMINISTRADOR)
            if casa.estado in (Estado.APROBADA, Estado.PENDIENTE, Estado.SUSPENDIDA) and admins.filter(
                usuario=cuenta,
            ).exists() and not admins.exclude(usuario=cuenta).exists():
                raise ValidationError("Transfiere la administración de sus casas antes de desactivar la cuenta.")
            if membresias_con_saldo(casa).filter(usuario=cuenta).exclude(saldo=0).exists():
                raise ValidationError("Liquida el saldo de la cuenta antes de desactivarla.")
            if reservas_vigentes(casa).filter(Q(deudor__usuario=cuenta) | Q(acreedor__usuario=cuenta)).exists():
                raise ValidationError("La cuenta tiene una liquidación abierta. Espera a que termine.")
    cuenta.is_active = activa
    cuenta.save(update_fields=["is_active"])
    _auditar(actor, "activar_cuenta" if activa else "desactivar_cuenta", motivo, cuenta=cuenta)
