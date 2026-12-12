from uuid import UUID

from django.core.management.base import BaseCommand, CommandError
from django.http import Http404

from gastos.liquidaciones import vincular_sesion
from gastos.models import Liquidacion
from gastos.stripe_checkout import StripeDatosInvalidos, StripeNoDisponible, recuperar_sesion


class Command(BaseCommand):
    help = "Vincula una sesión de prueba recuperada en Stripe. El webhook aplica el resultado."

    def add_arguments(self, parser):
        parser.add_argument("liquidacion", type=UUID)
        parser.add_argument("sesion")

    def handle(self, *args, **options):
        liquidacion = Liquidacion.objects.filter(pk=options["liquidacion"]).first()
        sesion_id = options["sesion"]
        if (
            not liquidacion or liquidacion.estado not in Liquidacion.ESTADOS_ABIERTOS
            or liquidacion.metodo == Liquidacion.Metodo.MANUAL or not sesion_id.startswith("cs_test_")
        ):
            raise CommandError("Se requiere una liquidación Stripe abierta y una sesión cs_test_.")
        try:
            sesion = recuperar_sesion(sesion_id)
            vincular_sesion(liquidacion.pk, liquidacion.organizacion_id, sesion)
        except (StripeDatosInvalidos, StripeNoDisponible, Http404) as error:
            raise CommandError(str(error)) from error
        self.stdout.write(self.style.SUCCESS(
            "Sesión vinculada. Si ya finalizó, reenvía su evento desde el sandbox de Stripe."
        ))
