import hashlib
import secrets
from datetime import timedelta

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone

from .models import Invitacion, Membresia, Organizacion
from .permisos import bloquear_plataforma


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


@transaction.atomic
def registrar_organizacion(formulario, usuario):
    bloquear_plataforma()
    if not get_user_model().objects.filter(pk=usuario.pk, is_active=True).exists():
        raise PermissionDenied
    organizacion = formulario.save()
    Membresia.objects.create(
        organizacion=organizacion, usuario=usuario, rol=Membresia.Rol.ADMINISTRADOR
    )
    return organizacion


@transaction.atomic
def emitir_invitacion(organizacion, usuario, correo, rol):
    organizacion = get_object_or_404(
        Organizacion.objects.select_for_update(), pk=organizacion.pk,
        estado=Organizacion.Estado.APROBADA,
    )
    if not organizacion.membresias.filter(
        usuario=usuario, usuario__is_active=True, activa=True, rol=Membresia.Rol.ADMINISTRADOR
    ).exists():
        raise PermissionDenied

    correo = correo.strip().lower()
    if organizacion.membresias.filter(
        activa=True, usuario__emailaddress__verified=True, usuario__emailaddress__email__iexact=correo
    ).exists():
        raise ValidationError("Ese correo ya pertenece a un miembro activo de la casa.")

    token = secrets.token_urlsafe(32)
    Invitacion.objects.update_or_create(
        organizacion=organizacion, correo=correo, aceptada_en=None,
        defaults={
            "rol": rol,
            "enviada_por": usuario,
            "hash_token": hash_token(token),
            "vence_en": timezone.now() + timedelta(days=3),
        },
    )
    return token


def correo_verificado(usuario, correo):
    return EmailAddress.objects.filter(user=usuario, email__iexact=correo, verified=True).exists()


def buscar_invitacion(token):
    return get_object_or_404(
        Invitacion.objects.select_related("organizacion"),
        hash_token=hash_token(token), organizacion__estado=Organizacion.Estado.APROBADA,
    )


@transaction.atomic
def aceptar_invitacion(token, usuario):
    bloquear_plataforma()
    invitacion = buscar_invitacion(token)
    get_object_or_404(
        Organizacion.objects.select_for_update(),
        pk=invitacion.organizacion_id, estado=Organizacion.Estado.APROBADA,
    )
    invitacion = buscar_invitacion(token)
    if not get_user_model().objects.filter(pk=usuario.pk, is_active=True).exists():
        raise PermissionDenied
    if not correo_verificado(usuario, invitacion.correo):
        raise PermissionDenied("Inicia sesión con la cuenta que verificó el correo invitado.")
    if not invitacion.disponible:
        raise ValidationError("La invitación venció o ya fue utilizada.")

    membresia, creada = Membresia.objects.get_or_create(
        organizacion=invitacion.organizacion, usuario=usuario,
        defaults={"rol": invitacion.rol},
    )
    if not creada and not membresia.activa:
        membresia.activa = True
        membresia.rol = invitacion.rol
        membresia.save(update_fields=["activa", "rol"])
    invitacion.aceptada_en = timezone.now()
    invitacion.save(update_fields=["aceptada_en"])
    return invitacion.organizacion
