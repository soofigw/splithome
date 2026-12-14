import uuid

from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower

from .archivos import AlmacenPrivado


class Categoria(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organizacion = models.ForeignKey("organizaciones.Organizacion", on_delete=models.PROTECT)
    nombre = models.CharField(max_length=80)
    activa = models.BooleanField(default=True)

    class Meta:
        ordering = ["nombre", "pk"]
        verbose_name = "categoría"
        verbose_name_plural = "categorías"
        constraints = [
            models.UniqueConstraint(Lower("nombre"), F("organizacion"), name="categoria_nombre_por_casa"),
        ]

    def __str__(self):
        return self.nombre


class Gasto(models.Model):
    class Estado(models.TextChoices):
        BORRADOR = "borrador", "Borrador"
        REVISION = "revision", "En revisión"
        DEVUELTO = "devuelto", "Devuelto"
        APROBADO = "aprobado", "Aprobado"
        ANULADO = "anulado", "Anulado"

    class Modalidad(models.TextChoices):
        IGUALES = "iguales", "Partes iguales"
        PORCENTAJES = "porcentajes", "Porcentajes"
        EXACTOS = "exactos", "Montos exactos"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organizacion = models.ForeignKey("organizaciones.Organizacion", on_delete=models.PROTECT)
    categoria = models.ForeignKey(Categoria, on_delete=models.PROTECT)
    autor = models.ForeignKey(
        "organizaciones.Membresia", on_delete=models.PROTECT, related_name="gastos_creados"
    )
    pagador = models.ForeignKey(
        "organizaciones.Membresia", on_delete=models.PROTECT, related_name="gastos_pagados"
    )
    participantes = models.ManyToManyField(
        "organizaciones.Membresia", through="Reparto", related_name="gastos_compartidos"
    )
    descripcion = models.CharField(max_length=200)
    fecha = models.DateField()
    importe_centavos = models.PositiveBigIntegerField()
    modalidad = models.CharField(max_length=12, choices=Modalidad.choices)
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.BORRADOR)
    ticket = models.FileField(storage=AlmacenPrivado(), max_length=150, blank=True)
    miniatura = models.FileField(storage=AlmacenPrivado(), max_length=150, blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha", "-creado_en", "pk"]
        constraints = [
            models.CheckConstraint(condition=Q(importe_centavos__gt=0), name="gasto_importe_positivo"),
            models.CheckConstraint(
                condition=Q(estado__in=["borrador", "revision", "devuelto", "aprobado", "anulado"]),
                name="gasto_estado_valido",
            ),
            models.CheckConstraint(
                condition=Q(modalidad__in=["iguales", "porcentajes", "exactos"]),
                name="gasto_modalidad_valida",
            ),
        ]
        indexes = [
            models.Index(fields=["organizacion", "fecha"]),
            models.Index(fields=["organizacion", "estado", "fecha"]),
        ]

    def __str__(self):
        return self.descripcion


class Reparto(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    gasto = models.ForeignKey(Gasto, on_delete=models.PROTECT, related_name="repartos")
    participante = models.ForeignKey(
        "organizaciones.Membresia", on_delete=models.PROTECT, related_name="repartos"
    )
    importe_centavos = models.PositiveBigIntegerField()
    puntos_porcentuales = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Centésimas de un punto porcentual. 100 % equivale a 10000."
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["gasto", "participante"], name="reparto_participante_unico"),
            models.CheckConstraint(
                condition=Q(puntos_porcentuales__isnull=True) | Q(
                    puntos_porcentuales__gt=0, puntos_porcentuales__lte=10000
                ),
                name="reparto_porcentaje_valido",
            ),
        ]


class CambioEstadoGasto(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    gasto = models.ForeignKey(Gasto, on_delete=models.PROTECT, related_name="historial")
    actor = models.ForeignKey("organizaciones.Membresia", on_delete=models.PROTECT)
    anterior = models.CharField(max_length=10, choices=Gasto.Estado.choices, blank=True)
    nuevo = models.CharField(max_length=10, choices=Gasto.Estado.choices)
    comentario = models.CharField(max_length=500, blank=True)
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha", "-pk"]
        verbose_name = "cambio de estado del gasto"
        verbose_name_plural = "cambios de estado de gastos"


class Liquidacion(models.Model):
    class Metodo(models.TextChoices):
        TARJETA = "card", "Tarjeta"
        OXXO = "oxxo", "OXXO"
        MANUAL = "manual", "Ajuste de prueba"

    class Estado(models.TextChoices):
        RESERVADA = "reservada", "Reservada"
        PENDIENTE = "pendiente", "Pendiente"
        CONFIRMADA = "confirmada", "Confirmada"
        FALLIDA = "fallida", "Fallida"
        EXPIRADA = "expirada", "Expirada"
        CANCELADA = "cancelada", "Cancelada"

    ESTADOS_ABIERTOS = (Estado.RESERVADA, Estado.PENDIENTE)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organizacion = models.ForeignKey("organizaciones.Organizacion", on_delete=models.PROTECT)
    deudor = models.ForeignKey(
        "organizaciones.Membresia", on_delete=models.PROTECT, related_name="liquidaciones_pagadas"
    )
    acreedor = models.ForeignKey(
        "organizaciones.Membresia", on_delete=models.PROTECT, related_name="liquidaciones_recibidas"
    )
    importe_centavos = models.PositiveBigIntegerField()
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.RESERVADA)
    metodo = models.CharField(max_length=8, choices=Metodo.choices, default=Metodo.TARJETA)
    version_checkout = models.PositiveSmallIntegerField(default=2, editable=False)
    sesion_stripe = models.CharField(max_length=255, unique=True, null=True, blank=True)
    pago_stripe = models.CharField(max_length=255, unique=True, null=True, blank=True)
    creada_en = models.DateTimeField(auto_now_add=True)
    actualizada_en = models.DateTimeField(auto_now=True)
    confirmada_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "liquidación"
        verbose_name_plural = "liquidaciones"
        constraints = [
            models.UniqueConstraint(
                fields=["organizacion"], condition=Q(estado__in=["reservada", "pendiente"]),
                name="liquidacion_abierta_por_casa",
            ),
            models.CheckConstraint(condition=Q(importe_centavos__gt=0), name="liquidacion_importe_positivo"),
            models.CheckConstraint(
                condition=Q(metodo__in=["card", "oxxo", "manual"]), name="liquidacion_metodo_valido"
            ),
            models.CheckConstraint(condition=~Q(deudor=F("acreedor")), name="liquidacion_personas_distintas"),
            models.CheckConstraint(
                condition=Q(estado__in=[
                    "reservada", "pendiente", "confirmada", "fallida", "expirada", "cancelada"
                ]),
                name="liquidacion_estado_valido",
            ),
        ]
        indexes = [models.Index(fields=["organizacion", "estado"])]


class EventoStripe(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    liquidacion = models.ForeignKey(Liquidacion, on_delete=models.PROTECT, related_name="eventos_stripe")
    identificador = models.CharField(max_length=255, unique=True)
    tipo = models.CharField(max_length=100)
    registrado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "evento de Stripe"
        verbose_name_plural = "eventos de Stripe"
