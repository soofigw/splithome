from dataclasses import dataclass

from django.db.models import BigIntegerField, OuterRef, Subquery, Sum
from django.db.models.functions import Coalesce

from organizaciones.models import Membresia

from .models import Gasto, Liquidacion, Reparto


def total_por_membresia(queryset, campo):
    total = queryset.filter(**{campo: OuterRef("pk")}).order_by().values(campo)
    total = total.annotate(total=Sum("importe_centavos")).values("total")
    return Coalesce(Subquery(total), 0, output_field=BigIntegerField())


def membresias_con_saldo(organizacion):
    aprobados = Gasto.objects.filter(organizacion=organizacion, estado=Gasto.Estado.APROBADO)
    repartos = Reparto.objects.filter(gasto__in=aprobados)
    confirmadas = Liquidacion.objects.filter(
        organizacion=organizacion, estado=Liquidacion.Estado.CONFIRMADA
    )
    saldo = (
        total_por_membresia(aprobados, "pagador")
        - total_por_membresia(repartos, "participante")
        + total_por_membresia(confirmadas, "deudor")
        - total_por_membresia(confirmadas, "acreedor")
    )
    return organizacion.membresias.select_related("usuario").annotate(saldo=saldo).order_by("pk")


@dataclass(frozen=True)
class PagoPropuesto:
    deudor: Membresia
    acreedor: Membresia
    importe_centavos: int

    @property
    def deuda_total(self):
        return -self.deudor.saldo


def proponer_liquidaciones(membresias):
    deudores = [(membresia, -membresia.saldo) for membresia in membresias if membresia.saldo < 0]
    acreedores = [(membresia, membresia.saldo) for membresia in membresias if membresia.saldo > 0]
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
