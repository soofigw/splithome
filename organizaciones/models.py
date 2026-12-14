import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


MEMBRESIA_HABILITADA = models.Q(activa=True, usuario__is_active=True)


class Organizacion(models.Model):
    class Estado(models.TextChoices):
        PENDIENTE = "pendiente", "Pendiente de aprobación"
        APROBADA = "aprobada", "Aprobada"
        RECHAZADA = "rechazada", "Rechazada"
        SUSPENDIDA = "suspendida", "Suspendida"
        ARCHIVADA = "archivada", "Archivada"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    nombre = models.CharField(max_length=100)
    descripcion = models.TextField(max_length=500, blank=True, db_default="")
    slug = models.SlugField(max_length=100, unique=True)
    estado = models.CharField(
        max_length=12, choices=Estado.choices, default=Estado.PENDIENTE, db_index=True
    )
    creada_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "organización"
        verbose_name_plural = "organizaciones"
        ordering = ["nombre", "slug"]
        permissions = [("aprobar_organizacion", "Puede aprobar organizaciones")]

    def __str__(self):
        return self.nombre


class Membresia(models.Model):
    class Rol(models.TextChoices):
        ADMINISTRADOR = "administrador", "Administrador del grupo"
        MIEMBRO = "miembro", "Miembro"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organizacion = models.ForeignKey(Organizacion, on_delete=models.PROTECT, related_name="membresias")
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="membresias"
    )
    rol = models.CharField(max_length=15, choices=Rol.choices)
    activa = models.BooleanField(default=True)
    creada_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "membresía"
        verbose_name_plural = "membresías"
        constraints = [
            models.UniqueConstraint(fields=["organizacion", "usuario"], name="membresia_casa_usuario"),
        ]

    def __str__(self):
        return f"{self.usuario.email} · {self.organizacion}"


class Invitacion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organizacion = models.ForeignKey(Organizacion, on_delete=models.PROTECT, related_name="invitaciones")
    correo = models.EmailField()
    rol = models.CharField(max_length=15, choices=Membresia.Rol.choices)
    enviada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    hash_token = models.CharField(max_length=64, unique=True, editable=False)
    creada_en = models.DateTimeField(auto_now_add=True)
    vence_en = models.DateTimeField()
    aceptada_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "invitación"
        verbose_name_plural = "invitaciones"
        constraints = [
            models.UniqueConstraint(
                fields=["organizacion", "correo"],
                condition=models.Q(aceptada_en__isnull=True),
                name="una_invitacion_abierta_por_correo",
            ),
        ]

    @property
    def disponible(self):
        return self.aceptada_en is None and self.vence_en > timezone.now()

    def __str__(self):
        return f"{self.correo} · {self.organizacion}"


class SolicitudCierre(models.Model):
    class Estado(models.TextChoices):
        PENDIENTE = "pendiente", "Pendiente"
        APROBADA = "aprobada", "Aprobada"
        RECHAZADA = "rechazada", "Rechazada"
        CANCELADA = "cancelada", "Cancelada"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organizacion = models.ForeignKey(Organizacion, null=True, on_delete=models.SET_NULL, related_name="cierres")
    casa_id_original = models.UUIDField(db_index=True)
    casa_nombre = models.CharField(max_length=100)
    solicitada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="cierres_solicitados")
    resuelta_por = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="cierres_resueltos")
    motivo = models.CharField(max_length=500)
    resolucion = models.CharField(max_length=500, blank=True)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.PENDIENTE, db_index=True)
    solicitada_en = models.DateTimeField(auto_now_add=True)
    resuelta_en = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["organizacion"], condition=models.Q(estado="pendiente"), name="un_cierre_pendiente_por_casa",
        )]
        ordering = ["-solicitada_en", "pk"]


class AccionAdministrativa(models.Model):
    organizacion = models.ForeignKey(Organizacion, null=True, on_delete=models.SET_NULL, related_name="auditoria")
    casa_id_original = models.UUIDField(null=True, db_index=True)
    casa_nombre = models.CharField(max_length=100, blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="acciones_administrativas")
    cuenta = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="acciones_recibidas")
    accion = models.CharField(max_length=40)
    motivo = models.CharField(max_length=500)
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha", "-pk"]

    @property
    def etiqueta(self):
        return self.accion.replace("_", " ").capitalize()
