import os
from datetime import datetime, time, timedelta
from uuid import NAMESPACE_URL, uuid5

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone

from gastos.demo_roommates import BOLSA, GASTOS_LAGUNA, GASTOS_MAGNOLIA, LAGUNA, MAGNOLIA, preparar_recibo
from gastos.liquidaciones import opciones_de_pago, reservar_pago, resolver_ajuste
from gastos.models import Categoria, CambioEstadoGasto, Gasto, Liquidacion, Reparto
from gastos.repartos import calcular_reparto
from organizaciones.models import Membresia, Organizacion


NOMBRES = {
    "sofia": "Sofía", "valeria": "Valeria", "diego": "Diego", "andrea": "Andrea",
    "camila": "Camila", "daniel": "Daniel", "mariana": "Mariana",
}
CASAS = {
    "depa-laguna": ("Depa Laguna", LAGUNA, GASTOS_LAGUNA),
    "casa-magnolia": ("Casa Magnolia", MAGNOLIA, GASTOS_MAGNOLIA),
}
CUENTA_REVISORA = "demo-admin@splithome.test"
Estado = Gasto.Estado


def id_demo(clave):
    return uuid5(NAMESPACE_URL, f"https://splithome.test/seed-roommates-demo/{clave}")


def correo_roommate(persona):
    return f"roomie-{persona}@splithome.test"


def _momento(fecha):
    return timezone.make_aware(datetime.combine(fecha, time(hour=10)))


class Command(BaseCommand):
    help = "Carga Depa Laguna y Casa Magnolia. Requiere seed_demo y SPLITHOME_DEMO_PASSWORD."

    def handle(self, *args, **options):
        archivos = []
        try:
            creada = self._cargar(archivos)
        except Exception:
            for storage, nombre in archivos:
                storage.delete(nombre)
            raise

        if creada:
            self.stdout.write(self.style.SUCCESS(
                f"Roomies creados: {len(NOMBRES)} cuentas, {len(CASAS)} casas y "
                f"{len(GASTOS_LAGUNA) + len(GASTOS_MAGNOLIA)} gastos."
            ))
        else:
            self.stdout.write("Los escenarios de roomies ya existen. Se conservaron sus datos actuales.")

    @transaction.atomic
    def _cargar(self, archivos):
        # La fila compartida con seed_demo serializa las cargas concurrentes.
        if not Group.objects.select_for_update().filter(name="Administradores de plataforma").first():
            raise CommandError("Aplica primero las migraciones de SplitHome.")
        marcas = Organizacion.objects.filter(pk__in=[id_demo(slug) for slug in CASAS]).count()
        if marcas == len(CASAS):
            return False
        if marcas or Organizacion.objects.filter(slug__in=CASAS).exists():
            raise CommandError("Encontré una colisión con las casas de roomies. Se conservaron los datos existentes.")

        usuarios = self._crear_cuentas()
        for slug, (nombre, residentes, consumos) in CASAS.items():
            casa = Organizacion.objects.create(
                pk=id_demo(slug), slug=slug, nombre=nombre, estado=Organizacion.Estado.APROBADA,
            )
            miembros = {
                persona: Membresia.objects.create(
                    organizacion=casa, usuario=usuarios[persona],
                    rol=Membresia.Rol.ADMINISTRADOR if indice == 0 else Membresia.Rol.MIEMBRO,
                )
                for indice, persona in enumerate(residentes)
            }
            if slug == "casa-magnolia":
                Membresia.objects.create(
                    organizacion=casa, usuario=usuarios["revisor"], rol=Membresia.Rol.MIEMBRO,
                )
            categorias = {
                nombre_categoria: Categoria.objects.create(organizacion=casa, nombre=nombre_categoria)
                for nombre_categoria in sorted({c.categoria for c in consumos})
            }
            admin = miembros[residentes[0]]
            for numero, consumo in enumerate(consumos, start=1):
                self._crear_gasto(casa, categorias[consumo.categoria], miembros, admin, consumo, numero, archivos)
                if consumo is BOLSA:
                    self._ajuste_historico(casa, miembros, consumo.fecha)
        return True

    def _crear_cuentas(self):
        modelo = get_user_model()
        correos = [correo_roommate(persona) for persona in NOMBRES]
        nombres = [f"roomie-{persona}" for persona in NOMBRES]
        if (
            modelo.objects.alias(usuario_normalizado=Lower("username"), correo_normalizado=Lower("email"))
            .filter(Q(usuario_normalizado__in=nombres) | Q(correo_normalizado__in=correos)).exists()
            or EmailAddress.objects.alias(correo_normalizado=Lower("email"))
            .filter(correo_normalizado__in=correos).exists()
        ):
            raise CommandError("Encontré una cuenta o correo de roomies existente. Se conservaron los datos.")

        revisor = modelo.objects.filter(email__iexact=CUENTA_REVISORA, is_active=True).first()
        if not revisor or not EmailAddress.objects.filter(
            user=revisor, email__iexact=CUENTA_REVISORA, verified=True,
        ).exists():
            raise CommandError("Ejecuta primero seed_demo. Se requiere la cuenta de revisión verificada.")

        password = os.environ.get("SPLITHOME_DEMO_PASSWORD", "")
        if len(password) < 12:
            raise CommandError("Define SPLITHOME_DEMO_PASSWORD con al menos 12 caracteres.")
        try:
            validate_password(password)
        except ValidationError as error:
            raise CommandError("La contraseña de demostración no cumple la política de Django.") from error

        cuentas = {"revisor": revisor}
        for persona, nombre in NOMBRES.items():
            cuenta = modelo.objects.create_user(
                username=f"roomie-{persona}", email=correo_roommate(persona),
                first_name=nombre, password=password,
            )
            EmailAddress.objects.create(user=cuenta, email=cuenta.email, verified=True, primary=True)
            cuentas[persona] = cuenta
        return cuentas

    def _crear_gasto(self, casa, categoria, miembros, admin, consumo, numero, archivos):
        actor = miembros[consumo.pagador]
        gasto = Gasto(
            pk=id_demo(f"{casa.slug}/gasto-{numero}"), organizacion=casa, descripcion=consumo.descripcion,
            categoria=categoria, autor=actor, pagador=actor, fecha=consumo.fecha,
            importe_centavos=consumo.importe, modalidad=consumo.modalidad, estado=consumo.estado,
        )
        reparto = calcular_reparto(
            gasto.importe_centavos, gasto.modalidad,
            [(miembros[persona].pk, valor) for persona, valor in consumo.partes],
        )
        recibo = preparar_recibo(consumo, casa.nombre, f"DEMO-{casa.slug}-{numero:02d}")
        extension, original, miniatura = recibo
        carpeta = f"{casa.pk}/{gasto.pk}/roommates"
        for campo, nombre, contenido in (
            (gasto.ticket, f"recibo.{extension}", original), (gasto.miniatura, "miniatura.jpg", miniatura),
        ):
            campo.save(f"{carpeta}/{nombre}", ContentFile(contenido), save=False)
            archivos.append((campo.storage, campo.name))
        gasto.save(force_insert=True)
        Gasto.objects.filter(pk=gasto.pk).update(creado_en=_momento(consumo.fecha))
        Reparto.objects.bulk_create([
            Reparto(gasto=gasto, participante_id=pk, importe_centavos=cuota, puntos_porcentuales=peso)
            for pk, cuota, peso in reparto
        ])
        self._historial(gasto, actor, admin)

    def _historial(self, gasto, autor, admin):
        pasos = [(Estado.BORRADOR, autor, "Registré el gasto y adjunté el comprobante.")]
        if gasto.estado in (Estado.REVISION, Estado.APROBADO, Estado.DEVUELTO):
            pasos.append((Estado.REVISION, autor, "Envié el gasto para revisión."))
        if gasto.estado == Estado.APROBADO:
            pasos.append((Estado.APROBADO, admin, "El importe y el reparto coinciden con el comprobante."))
        elif gasto.estado == Estado.DEVUELTO:
            pasos.append((Estado.DEVUELTO, admin, "Hace falta un comprobante más legible para revisar el importe."))
        elif gasto.estado == Estado.ANULADO:
            pasos.append((Estado.ANULADO, autor, "Era un registro duplicado."))
        anterior = ""
        for indice, (estado, actor, comentario) in enumerate(pasos):
            cambio = CambioEstadoGasto.objects.create(
                gasto=gasto, actor=actor, anterior=anterior, nuevo=estado, comentario=comentario,
            )
            CambioEstadoGasto.objects.filter(pk=cambio.pk).update(
                fecha=_momento(gasto.fecha) + timedelta(minutes=30 * indice)
            )
            anterior = estado

    def _ajuste_historico(self, casa, miembros, fecha):
        # Se usa el mismo flujo manual que la app, hasta cancelar. No se registra un abono.
        opcion, = opciones_de_pago(casa)
        deudor = miembros["diego"]
        ajuste = reservar_pago(deudor, opcion.token, Liquidacion.Metodo.MANUAL)
        resolver_ajuste(deudor, ajuste.pk, confirmar=False)
        Liquidacion.objects.filter(pk=ajuste.pk).update(
            creada_en=_momento(fecha) + timedelta(hours=2),
            actualizada_en=_momento(fecha) + timedelta(hours=3),
        )
