from datetime import timedelta

from django.core.management.base import CommandError
from django.db import transaction
from django.utils import timezone

from gastos.demo_depa304 import APUNTES, CONSUMOS_DEPA304
from gastos.demo_roommates import LAGUNA
from gastos.liquidaciones import MAXIMO_OXXO, MINIMO_STRIPE
from gastos.models import Categoria, CambioEstadoGasto, Gasto, Liquidacion
from gastos.saldos import membresias_con_saldo, proponer_liquidaciones
from organizaciones.models import Membresia, Organizacion

from .seed_roommates_demo import Command as CargaRoomies
from .seed_roommates_demo import Estado, NOMBRES, _momento, correo_roommate, id_demo


APELLIDOS = {"sofia": "Gutiérrez", "valeria": "Martínez", "diego": "Ramírez", "andrea": "López"}
SLUG = "depa-laguna"


class Command(CargaRoomies):
    help = "Complementa seed_roommates_demo con Depa 304 sin reinicializar las casas."

    def handle(self, *args, **options):
        archivos = []
        try:
            cantidad = self._actualizar(archivos)
        except Exception:
            for storage, nombre in archivos:
                storage.delete(nombre)
            raise

        if cantidad:
            self.stdout.write(self.style.SUCCESS(f"Depa 304 actualizado. Se agregaron {cantidad} gastos."))
        else:
            self.stdout.write("Los gastos de Depa 304 ya existen. Se conservaron los datos actuales.")

    @transaction.atomic
    def _actualizar(self, archivos):
        casas = {
            casa.slug: casa for casa in Organizacion.objects.select_for_update()
            .filter(pk__in=[id_demo(SLUG), id_demo("casa-magnolia")]).order_by("pk")
        }
        if set(casas) != {SLUG, "casa-magnolia"}:
            raise CommandError("Se requieren las dos casas originales de seed_roommates_demo.")

        casa, magnolia = casas[SLUG], casas["casa-magnolia"]
        ids = [id_demo(f"{SLUG}/gasto-{numero}") for numero in CONSUMOS_DEPA304]
        previos = Gasto.objects.filter(pk__in=ids)
        cantidad = previos.count()
        if cantidad == len(ids) and not previos.exclude(organizacion=casa).exists():
            return 0
        if cantidad:
            raise CommandError("Hay una carga parcial o una colisión de UUID. No se modificaron datos.")

        if (
            casa.estado != Organizacion.Estado.APROBADA
            or magnolia.estado != Organizacion.Estado.APROBADA
            or casa.nombre not in ("Depa Laguna", "Depa 304")
        ):
            raise CommandError("Las casas ya no coinciden con el escenario previsto. No se modificaron datos.")
        if Liquidacion.objects.filter(organizacion=casa, estado__in=Liquidacion.ESTADOS_ABIERTOS).exists():
            raise CommandError("Hay una liquidación abierta en Depa 304. Resuélvela antes de cargar los gastos.")
        if any(consumo.fecha > timezone.localdate() for consumo in CONSUMOS_DEPA304.values()):
            raise CommandError("La fecha local aún no permite cargar todos los gastos sin fechas futuras.")

        miembros = {}
        for persona in LAGUNA:
            rol = Membresia.Rol.ADMINISTRADOR if persona == "sofia" else Membresia.Rol.MIEMBRO
            miembro = Membresia.objects.select_related("usuario").filter(
                organizacion=casa, usuario__username=f"roomie-{persona}",
                usuario__email=correo_roommate(persona), usuario__is_active=True, rol=rol, activa=True,
            ).first()
            if not miembro:
                raise CommandError(f"La membresía original de {NOMBRES[persona]} cambió. Revisa el escenario.")
            miembros[persona] = miembro

        if casa.nombre != "Depa 304":
            casa.nombre = "Depa 304"
            casa.save(update_fields=["nombre"])

        for persona, miembro in miembros.items():
            usuario = miembro.usuario
            # Completar únicamente el perfil ficticio original que todavía no tiene apellido.
            if usuario.first_name == NOMBRES[persona] and not usuario.last_name:
                type(usuario).objects.filter(
                    pk=usuario.pk, first_name=NOMBRES[persona], last_name="",
                ).update(last_name=APELLIDOS[persona])

        Membresia.objects.get_or_create(
            organizacion=magnolia, usuario=miembros["sofia"].usuario,
            defaults={"rol": Membresia.Rol.MIEMBRO},
        )

        categorias = {
            categoria.nombre: categoria
            for categoria in Categoria.objects.filter(organizacion=casa)
        }
        for numero, consumo in CONSUMOS_DEPA304.items():
            categoria = categorias.get(consumo.categoria)
            if categoria is None:
                categoria = Categoria.objects.create(organizacion=casa, nombre=consumo.categoria)
                categorias[consumo.categoria] = categoria
            elif not categoria.activa:
                raise CommandError(f"La categoría {consumo.categoria} está archivada. No se cambiaron datos.")
            self._crear_gasto(casa, categoria, miembros, miembros["sofia"], consumo, numero, archivos)

        self._comprobar_escenario(casa, miembros)
        return len(ids)

    def _historial(self, gasto, autor, admin):
        pasos = [(Estado.BORRADOR, autor, APUNTES.get(gasto.descripcion, "Dejo el ticket para cuadrar la cuenta."))]
        if gasto.estado == Estado.APROBADO:
            pasos.extend([
                (Estado.REVISION, autor, "Ya quedó el reparto entre quienes lo compartimos."),
                (Estado.APROBADO, admin, "Revisé el total con el ticket y ya quedó en la cuenta del depa."),
            ])
        anterior = ""
        for indice, (nuevo, actor, comentario) in enumerate(pasos):
            cambio = CambioEstadoGasto.objects.create(
                gasto=gasto, anterior=anterior, nuevo=nuevo, actor=actor, comentario=comentario,
            )
            CambioEstadoGasto.objects.filter(pk=cambio.pk).update(
                fecha=_momento(gasto.fecha) + timedelta(minutes=30 * indice)
            )
            anterior = nuevo

    def _comprobar_escenario(self, casa, miembros):
        saldos = list(membresias_con_saldo(casa))
        por_id = {m.pk: m.saldo for m in saldos}
        propuestas = proponer_liquidaciones(saldos)
        esperadas = {(miembros[persona].pk, miembros["sofia"].pk) for persona in ("valeria", "diego")}
        if (
            por_id[miembros["andrea"].pk] != 0
            or {(p.deudor.pk, p.acreedor.pk) for p in propuestas} != esperadas
            or any(not MINIMO_STRIPE <= p.importe_centavos <= MAXIMO_OXXO for p in propuestas)
        ):
            raise CommandError("El historial actual no produce las dos propuestas esperadas. Se revirtió la carga.")
        andrea = miembros["andrea"]
        gastos_pendientes = Gasto.objects.filter(
            organizacion=casa, estado__in=[Estado.BORRADOR, Estado.REVISION, Estado.DEVUELTO]
        )
        if (
            gastos_pendientes.filter(autor=andrea).exists()
            or gastos_pendientes.filter(pagador=andrea).exists()
            or gastos_pendientes.filter(participantes=andrea).exists()
        ):
            raise CommandError("Andrea tiene gastos pendientes. Se revirtió la carga para conservar sus datos.")
