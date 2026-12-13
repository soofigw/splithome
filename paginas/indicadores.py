from uuid import uuid4

from django.core.cache import cache
from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from organizaciones.models import Organizacion


VERSION_CASAS = "inicio:casas:version"
VIGENCIA = 300


def version_publica():
    # Una respuesta anterior solo puede escribirse bajo su generación original.
    return cache.get_or_set(VERSION_CASAS, lambda: uuid4().hex, timeout=86400)


def total_casas_publico(version=None):
    version = version or version_publica()
    return cache.get_or_set(
        f"inicio:casas:{version}",
        lambda: Organizacion.objects.filter(estado=Organizacion.Estado.APROBADA).count(),
        timeout=VIGENCIA,
    )


def invalidar_total_casas(using=None):
    transaction.on_commit(lambda: cache.delete(VERSION_CASAS), using=using, robust=True)


@receiver(post_save, sender=Organizacion)
@receiver(post_delete, sender=Organizacion)
def al_cambiar_casa(sender, using, **kwargs):
    invalidar_total_casas(using)
