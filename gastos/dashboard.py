from datetime import date

from django import forms
from django.db.models import Count, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from .models import Gasto, Liquidacion, Reparto
from .saldos import membresias_con_saldo, proponer_liquidaciones, total_por_membresia


MESES = (
    "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
    "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre",
)


class FiltroPeriodo(forms.Form):
    mes = forms.TypedChoiceField(
        label="Mes", required=False, coerce=int, empty_value=None,
        choices=[("", "Todos los meses"), *enumerate(MESES, start=1)],
    )
    anio = forms.IntegerField(
        label="Año", required=False, min_value=1, max_value=9998,
        widget=forms.NumberInput(attrs={"inputmode": "numeric"}),
    )

    def __init__(self, datos):
        actual = timezone.localdate().year
        super().__init__({"anio": actual, **{campo: datos[campo] for campo in self.base_fields if campo in datos}})
        self.anio_actual = actual

    def clean_anio(self):
        return self.cleaned_data["anio"] or self.anio_actual

    def rango(self):
        anio, mes = self.cleaned_data["anio"], self.cleaned_data["mes"]
        inicio = date(anio, mes or 1, 1)
        if not mes or mes == 12:
            fin = date(anio + 1, 1, 1)
        else:
            fin = date(anio, mes + 1, 1)
        return inicio, fin


def gastos_del_periodo(casa, filtro):
    inicio, fin = filtro.rango()
    return Gasto.objects.filter(organizacion=casa, fecha__gte=inicio, fecha__lt=fin)


def resumen_de_casa(casa, membresia, filtro):
    gastos = gastos_del_periodo(casa, filtro)
    aprobados = gastos.filter(estado=Gasto.Estado.APROBADO)
    cifras = aprobados.aggregate(total=Sum("importe_centavos", default=0), registrados=Count("pk"))
    por_categoria = list(aprobados.order_by().values("categoria__nombre").annotate(
        total=Sum("importe_centavos")
    ).order_by("-total", "categoria__nombre"))
    for fila in por_categoria:
        fila["proporcion"] = fila["total"] * 100 // cifras["total"]

    anio = filtro.cleaned_data["anio"]
    mensual = Gasto.objects.filter(
        organizacion=casa, estado=Gasto.Estado.APROBADO,
        fecha__gte=date(anio, 1, 1), fecha__lt=date(anio + 1, 1, 1),
    ).order_by().annotate(mes=TruncMonth("fecha")).values("mes").annotate(total=Sum("importe_centavos"))
    totales_mensuales = {fila["mes"].month: fila["total"] for fila in mensual}
    maximo = max(totales_mensuales.values(), default=1)
    tendencia = [
        {"mes": nombre, "total": valor, "alto": valor * 100 // maximo}
        for indice, nombre in enumerate(MESES, start=1)
        for valor in [totales_mensuales.get(indice, 0)]
    ]

    miembros = list(membresias_con_saldo(casa).annotate(
        pagado=total_por_membresia(aprobados, "pagador"),
        asignado=total_por_membresia(Reparto.objects.filter(gasto__in=aprobados), "participante"),
    ))
    saldo = next((m.saldo for m in miembros if m.pk == membresia.pk), 0)
    integrantes = sum(m.activa for m in miembros)
    por_integrante = sorted(
        (m for m in miembros if m.activa or m.pagado or m.asignado),
        key=lambda m: (not m.activa, m.usuario.email),
    )
    return {
        **cifras, "por_categoria": por_categoria, "tendencia": tendencia, "anio": anio,
        "hay_tendencia": bool(totales_mensuales),
        "por_integrante": por_integrante, "integrantes": integrantes,
        "debo": max(-saldo, 0), "me_deben": max(saldo, 0),
        "pendientes": Liquidacion.objects.filter(
            organizacion=casa, estado__in=Liquidacion.ESTADOS_ABIERTOS
        ).count(),
        "recientes": gastos.select_related("categoria", "pagador__usuario")[:5],
        "propuestas": proponer_liquidaciones(miembros),
    }
