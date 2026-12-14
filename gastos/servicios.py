import uuid

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q
from django.db.models.deletion import ProtectedError
from django.shortcuts import get_object_or_404

from organizaciones.models import MEMBRESIA_HABILITADA, Membresia, Organizacion

from .avisos import avisar_gasto_devuelto
from .models import Categoria, CambioEstadoGasto, Gasto, Liquidacion, Reparto
from .repartos import calcular_reparto
from .saldos import membresias_con_saldo


Estado = Gasto.Estado
PENDIENTES = (Estado.BORRADOR, Estado.REVISION, Estado.DEVUELTO)
TRANSICIONES = {
    "enviar": (Estado.REVISION, "Enviar a revisión", False, False),
    "devolver": (Estado.DEVUELTO, "Devolver", True, True),
    "aprobar": (Estado.APROBADO, "Aprobar", True, False),
    "anular": (Estado.ANULADO, "Anular", False, True),
}
ACCIONES_POR_ESTADO = {
    Estado.BORRADOR: ("enviar", "anular"),
    Estado.DEVUELTO: ("enviar", "anular"),
    Estado.REVISION: ("devolver", "aprobar", "anular"),
    Estado.APROBADO: ("anular",),
    Estado.ANULADO: (),
}


def bloquear_organizacion(organizacion_id):
    return get_object_or_404(
        Organizacion.objects.select_for_update(), pk=organizacion_id,
        estado=Organizacion.Estado.APROBADA,
    )


def bloquear_casa(membresia):
    casa = bloquear_organizacion(membresia.organizacion_id)
    actor = get_object_or_404(casa.membresias, MEMBRESIA_HABILITADA, pk=membresia.pk)
    return casa, actor


def _es_admin(actor):
    return actor.rol == Membresia.Rol.ADMINISTRADOR


def _tiene_permiso(gasto, actor, accion):
    solo_admin = TRANSICIONES[accion][2]
    if accion == "enviar":
        return gasto.autor_id == actor.pk
    if solo_admin or gasto.estado in (Estado.APROBADO, Estado.REVISION):
        return _es_admin(actor)
    return _es_admin(actor) or gasto.autor_id == actor.pk


def acciones_disponibles(gasto, actor):
    return [
        (clave, TRANSICIONES[clave][1], TRANSICIONES[clave][3])
        for clave in ACCIONES_POR_ESTADO[gasto.estado] if _tiene_permiso(gasto, actor, clave)
    ]


def puede_editar(gasto, actor):
    return (
        (gasto.estado in (Estado.BORRADOR, Estado.DEVUELTO) and gasto.autor_id == actor.pk)
        or (gasto.estado == Estado.APROBADO and _es_admin(actor))
    )


def _bloquear_si_hay_pago(casa):
    if Liquidacion.objects.filter(organizacion=casa, estado__in=Liquidacion.ESTADOS_ABIERTOS).exists():
        raise ValidationError("Hay una liquidación pendiente. Espera a que termine para modificar saldos o salir.")


def _saldos_inactivos(casa):
    return dict(membresias_con_saldo(casa).exclude(MEMBRESIA_HABILITADA).values_list("pk", "saldo"))


def _proteger_saldos_inactivos(casa, saldos_anteriores):
    # Un saldo histórico sin cambios no debe impedir corregir otros gastos.
    if any(
        saldo != 0 and saldo != saldos_anteriores.get(pk, 0)
        for pk, saldo in _saldos_inactivos(casa).items()
    ):
        raise ValidationError(
            "El cambio dejaría un saldo pendiente a un integrante que ya salió de la casa o tiene su cuenta desactivada."
        )


def _registrar_historial(gasto, actor, anterior, comentario):
    CambioEstadoGasto.objects.create(
        gasto=gasto, actor=actor, anterior=anterior, nuevo=gasto.estado, comentario=comentario
    )


def _validar_relaciones(casa, gasto, categoria_id, pagador_id, participantes):
    categorias = Categoria.objects.filter(organizacion=casa, pk=categoria_id)
    if not categorias.filter(Q(activa=True) | Q(pk=gasto.categoria_id)).exists():
        raise ValidationError("Selecciona una categoría disponible en esta casa.")

    ids = set(participantes) | {pagador_id}
    elegibles = MEMBRESIA_HABILITADA
    if gasto.estado == Estado.APROBADO:
        anteriores = list(gasto.repartos.values_list("participante_id", flat=True))
        elegibles |= Q(pk__in=anteriores + [gasto.pagador_id])
    habilitadas = set(casa.membresias.filter(elegibles, pk__in=ids).values_list("pk", flat=True))
    if not ids <= habilitadas:
        raise ValidationError("El pagador y los participantes deben tener una membresía y una cuenta activas en esta casa.")


def guardar_gasto(
    membresia, *, descripcion, fecha, categoria_id, pagador_id, importe_centavos,
    modalidad, participantes, gasto_id=None, comentario="", ticket_preparado=None, envio_id=None,
):
    nuevos_archivos = []
    try:
        with transaction.atomic():
            casa, actor = bloquear_casa(membresia)
            if envio_id and not gasto_id:
                previo = Gasto.objects.filter(pk=envio_id).first()
                if previo:
                    if previo.organizacion_id != casa.pk or previo.autor_id != actor.pk:
                        raise ValidationError("El formulario no corresponde a este gasto.")
                    return previo
            gasto = get_object_or_404(Gasto, organizacion=casa, pk=gasto_id) if gasto_id else Gasto(
                organizacion=casa, autor=actor, **({"pk": envio_id} if envio_id else {})
            )
            if gasto_id and not puede_editar(gasto, actor):
                raise PermissionDenied
            aprobado = gasto.estado == Estado.APROBADO
            comentario = comentario.strip()
            if aprobado:
                _bloquear_si_hay_pago(casa)
                if not comentario:
                    raise ValidationError("Indica el motivo de la corrección.")
                saldos_anteriores = _saldos_inactivos(casa)
            reparto = calcular_reparto(importe_centavos, modalidad, participantes)
            _validar_relaciones(casa, gasto, categoria_id, pagador_id, [parte[0] for parte in reparto])
            gasto.descripcion = descripcion
            gasto.fecha = fecha
            gasto.categoria_id = categoria_id
            gasto.pagador_id = pagador_id
            gasto.importe_centavos = importe_centavos
            gasto.modalidad = modalidad
            gasto.save(force_insert=not gasto_id)
            gasto.repartos.all().delete()
            Reparto.objects.bulk_create([
                Reparto(gasto=gasto, participante_id=id_, importe_centavos=cuota, puntos_porcentuales=peso)
                for id_, cuota, peso in reparto
            ])
            if aprobado:
                _proteger_saldos_inactivos(casa, saldos_anteriores)
            if not gasto_id or aprobado:
                _registrar_historial(gasto, actor, Estado.APROBADO if aprobado else "", comentario)
            if ticket_preparado:
                _guardar_ticket(gasto, ticket_preparado, nuevos_archivos)
    except Exception:
        for almacen, nombre in nuevos_archivos:
            almacen.delete(nombre)
        raise
    return gasto


def _guardar_ticket(gasto, ticket, nuevos_archivos):
    extension, contenido, miniatura = ticket
    carpeta = f"{gasto.organizacion_id}/{gasto.pk}/{uuid.uuid4()}"
    for campo, nombre, datos in (
        (gasto.ticket, f"ticket.{extension}", contenido),
        (gasto.miniatura, "miniatura.jpg", miniatura),
    ):
        almacen, anterior = campo.storage, campo.name
        if datos is not None:
            campo.save(f"{carpeta}/{nombre}", ContentFile(datos), save=False)
            nuevos_archivos.append((almacen, campo.name))
        else:
            campo.name = ""
        if anterior:
            transaction.on_commit(lambda a=almacen, n=anterior: a.delete(n), robust=True)
    gasto.save(update_fields=["ticket", "miniatura"])


@transaction.atomic
def cambiar_estado(membresia, gasto_id, accion, comentario):
    casa, actor = bloquear_casa(membresia)
    gasto = get_object_or_404(Gasto, organizacion=casa, pk=gasto_id)
    if accion not in TRANSICIONES:
        raise ValidationError("Acción desconocida.")
    if not _tiene_permiso(gasto, actor, accion):
        raise PermissionDenied
    if accion not in ACCIONES_POR_ESTADO[gasto.estado]:
        raise ValidationError("Esta acción no está disponible en el estado actual del gasto.")
    nuevo, _, _, requiere_motivo = TRANSICIONES[accion]
    comentario = comentario.strip()
    if len(comentario) > 500:
        raise ValidationError("El comentario debe tener como máximo 500 caracteres.")
    if requiere_motivo and not comentario:
        raise ValidationError("Escribe un motivo para realizar esta acción.")
    anterior = gasto.estado
    if Estado.APROBADO in (anterior, nuevo):
        _bloquear_si_hay_pago(casa)
    if anterior == Estado.APROBADO:
        saldos_anteriores = _saldos_inactivos(casa)
    if nuevo in (Estado.REVISION, Estado.APROBADO):
        repartos = list(gasto.repartos.values_list("participante_id", "importe_centavos"))
        if not repartos or sum(cuota for _, cuota in repartos) != gasto.importe_centavos or not gasto.ticket:
            raise ValidationError("Completa el ticket y el reparto antes de continuar.")
        _validar_relaciones(casa, gasto, gasto.categoria_id, gasto.pagador_id, [id_ for id_, _ in repartos])
    gasto.estado = nuevo
    gasto.save(update_fields=["estado"])
    if anterior == Estado.APROBADO:
        _proteger_saldos_inactivos(casa, saldos_anteriores)
    _registrar_historial(gasto, actor, anterior, comentario)
    if nuevo == Estado.DEVUELTO:
        transaction.on_commit(lambda: avisar_gasto_devuelto(gasto, comentario), robust=True)
    return gasto


@transaction.atomic
def salir_de_casa(membresia):
    casa, actor = bloquear_casa(membresia)
    _bloquear_si_hay_pago(casa)
    if membresias_con_saldo(casa).get(pk=actor.pk).saldo != 0:
        raise ValidationError("Liquida tu saldo antes de salir de la casa.")
    if Gasto.objects.filter(organizacion=casa, estado__in=PENDIENTES).filter(
        Q(autor=actor) | Q(pagador=actor) | Q(participantes=actor)
    ).exists():
        raise ValidationError("Hay gastos pendientes en los que participas. Resuélvelos antes de salir.")
    if _es_admin(actor) and not casa.membresias.filter(
        MEMBRESIA_HABILITADA, rol=Membresia.Rol.ADMINISTRADOR
    ).exclude(pk=actor.pk).exists():
        raise ValidationError("La casa debe conservar al menos una persona administradora.")
    actor.activa = False
    actor.save(update_fields=["activa"])


@transaction.atomic
def guardar_categoria(membresia, nombre, activa=True, categoria_id=None):
    casa, actor = bloquear_casa(membresia)
    if not _es_admin(actor):
        raise PermissionDenied
    categoria = get_object_or_404(Categoria, organizacion=casa, pk=categoria_id) if categoria_id else (
        Categoria(organizacion=casa)
    )
    if Categoria.objects.filter(organizacion=casa, nombre__iexact=nombre).exclude(pk=categoria.pk).exists():
        raise ValidationError("Ya existe una categoría con ese nombre en esta casa.")
    categoria.nombre = nombre
    categoria.activa = activa
    categoria.save()
    return categoria


@transaction.atomic
def eliminar_categoria(membresia, categoria_id):
    casa, actor = bloquear_casa(membresia)
    categoria = get_object_or_404(Categoria, organizacion=casa, pk=categoria_id)
    if not _es_admin(actor):
        raise PermissionDenied
    try:
        categoria.delete()
    except ProtectedError as error:
        raise ValidationError(
            "Esta categoría tiene gastos asociados y no se puede eliminar. Puedes desactivarla."
        ) from error
