from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db.models import BigIntegerField, OuterRef, Q, Subquery, Sum
from django.db.models.functions import Coalesce

from organizaciones.models import Membresia

from .models import Gasto, Liquidacion, Reparto


def total_por_membresia(queryset, campo):
    total = queryset.filter(**{campo: OuterRef("pk")}).order_by().values(campo)
    total = total.annotate(total=Sum("importe_centavos")).values("total")
    return Coalesce(Subquery(total), 0, output_field=BigIntegerField())


def membresias_con_saldo(organizacion):
    return organizacion.membresias.select_related("usuario").annotate(saldo=saldo_membresia(organizacion.pk)).order_by("pk")


def reservas_vigentes(organizacion):
    return Liquidacion.objects.filter(organizacion=organizacion, estado__in=Liquidacion.ESTADOS_ABIERTOS)


def membresias_con_capacidad(organizacion):
    reservas = reservas_vigentes(organizacion)
    return membresias_con_saldo(organizacion).annotate(
        reservado_saliente=total_por_membresia(reservas, "deudor"),
        reservado_entrante=total_por_membresia(reservas, "acreedor"),
    )


def saldo_disponible(miembro, *, liberar=0):
    if not (miembro.activa and miembro.usuario.is_active):
        return 0
    if miembro.saldo < 0:
        return min(miembro.saldo + miembro.reservado_saliente - liberar, 0)
    if miembro.saldo > 0:
        return max(miembro.saldo - miembro.reservado_entrante + liberar, 0)
    return 0


def capacidad_de_pago(deudor, acreedor, *, liberar=0):
    return max(0, min(
        -saldo_disponible(deudor, liberar=liberar),
        saldo_disponible(acreedor, liberar=liberar),
    ))


def proteger_reservas(organizacion):
    if not reservas_vigentes(organizacion).exists():
        return
    participantes = membresias_con_capacidad(organizacion).filter(
        Q(reservado_saliente__gt=0) | Q(reservado_entrante__gt=0)
    )
    for miembro in participantes:
        if (
            miembro.reservado_saliente > max(-miembro.saldo, 0)
            or miembro.reservado_entrante > max(miembro.saldo, 0)
        ):
            raise ValidationError("El cambio afectaría una liquidación pendiente. Conserva el importe reservado.")


def saldo_membresia(organizacion_id):
    aprobados = Gasto.objects.filter(organizacion_id=organizacion_id, estado=Gasto.Estado.APROBADO)
    repartos = Reparto.objects.filter(gasto__organizacion_id=organizacion_id, gasto__estado=Gasto.Estado.APROBADO)
    confirmadas = Liquidacion.objects.filter(
        organizacion_id=organizacion_id, estado=Liquidacion.Estado.CONFIRMADA
    )
    return (
        total_por_membresia(aprobados, "pagador")
        - total_por_membresia(repartos, "participante")
        + total_por_membresia(confirmadas, "deudor")
        - total_por_membresia(confirmadas, "acreedor")
    )


@dataclass(frozen=True)
class PagoPropuesto:
    deudor: Membresia
    acreedor: Membresia
    importe_centavos: int

    @property
    def deuda_total(self):
        return -self.deudor.saldo


def proponer_liquidaciones(membresias, *, descontar_reservas=False):
    saldos = [
        (miembro, saldo_disponible(miembro) if descontar_reservas else miembro.saldo)
        for miembro in membresias
    ]
    deudores = [(miembro, -saldo) for miembro, saldo in saldos if saldo < 0]
    acreedores = [(miembro, saldo) for miembro, saldo in saldos if saldo > 0]
    pagos = []
    d = a = 0
    while d < len(deudores) and a < len(acreedores):
        deudor, deuda = deudores[d]
        acreedor, credito = acreedores[a]
        importe = min(deuda, credito)
        pagos.append(PagoPropuesto(deudor, acreedor, importe))
        deudores[d] = (deudor, deuda - importe)
        acreedores[a] = (acreedor, credito - importe)
        d += int(deuda == importe)
        a += int(credito == importe)
    return pagos
