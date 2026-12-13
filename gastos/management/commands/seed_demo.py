import os
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from uuid import NAMESPACE_URL, uuid5

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFont

from gastos.archivos import preparar_ticket
from gastos.models import Categoria, CambioEstadoGasto, Gasto, Reparto
from gastos.repartos import calcular_reparto
from organizaciones.models import Membresia, Organizacion


CUENTAS = ("plataforma", "admin", "tarjeta", "oxxo", "saldo-cero")
DOMINIO = "splithome.test"
CASAS = {"tarjeta": "Demo Tarjeta", "oxxo": "Demo OXXO"}
CATEGORIAS = ("Renta", "Supermercado", "Servicios", "Transporte", "Entretenimiento", "Otros")
Estado = Gasto.Estado
Modalidad = Gasto.Modalidad


def uuid_demo(clave):
    return uuid5(NAMESPACE_URL, f"https://{DOMINIO}/seed-demo/{clave}")


def correo_demo(cuenta):
    return f"demo-{cuenta}@{DOMINIO}"


def ticket_demo(categoria, importe, fecha):
    imagen = Image.new("RGB", (640, 440), "#f4f5f0")
    dibujo = ImageDraw.Draw(imagen)
    dibujo.rounded_rectangle((30, 25, 610, 410), radius=24, fill="white", outline="#b8c7be", width=2)
    titulo = ImageFont.load_default(size=34)
    texto = ImageFont.load_default(size=24)
    dibujo.text((62, 58), "SplitHome DEMO", fill="#065f46", font=titulo)
    dibujo.text((62, 117), "TICKET FICTICIO / SIN VALIDEZ", fill="#414d45", font=texto)
    dibujo.line((62, 167, 578, 167), fill="#b8c7be", width=2)
    dibujo.text((62, 191), categoria, fill="#132d23", font=texto)
    dibujo.text((62, 241), fecha.isoformat(), fill="#414d45", font=texto)
    dibujo.text((62, 307), f"Total: ${Decimal(importe) / 100:,.2f} MXN", fill="#065f46", font=titulo)
    salida = BytesIO()
    imagen.save(salida, format="PNG")
    return preparar_ticket(SimpleUploadedFile("demo.png", salida.getvalue(), content_type="image/png"))


class Command(BaseCommand):
    help = "Crea un escenario ficticio único para SplitHome usando SPLITHOME_DEMO_PASSWORD."

    def handle(self, *args, **options):
        archivos_nuevos = []
        try:
            creada = self._sembrar(archivos_nuevos)
        except Exception:
            for almacen, ruta in archivos_nuevos:
                almacen.delete(ruta)
            raise
        if creada:
            self.stdout.write(self.style.SUCCESS("Demostración creada: 5 cuentas, 2 casas y 7 gastos."))
        else:
            self.stdout.write("La demostración ya existe. Se conservaron sus datos actuales.")

    @transaction.atomic
    def _sembrar(self, archivos_nuevos):
        grupo = Group.objects.select_for_update().filter(name="Administradores de plataforma").first()
        if not grupo:
            raise CommandError("Aplica las migraciones antes de crear los datos de demostración.")

        ids_casas = [uuid_demo(clave) for clave in CASAS]
        marcas = Organizacion.objects.filter(pk__in=ids_casas).count()
        if marcas == len(CASAS):
            return False
        if marcas or Organizacion.objects.filter(slug__in=[f"demo-{clave}" for clave in CASAS]).exists():
            raise CommandError("Ya existe una casa con un identificador de demostración. No se cambió ningún dato.")

        usuarios_modelo = get_user_model()
        nombres = [f"demo-{cuenta}" for cuenta in CUENTAS]
        correos = [correo_demo(cuenta) for cuenta in CUENTAS]
        if (
            usuarios_modelo.objects.alias(
                usuario_normalizado=Lower("username"), correo_normalizado=Lower("email")
            ).filter(Q(usuario_normalizado__in=nombres) | Q(correo_normalizado__in=correos)).exists()
            or EmailAddress.objects.alias(correo_normalizado=Lower("email"))
            .filter(correo_normalizado__in=correos).exists()
        ):
            raise CommandError("Ya existe una cuenta o correo de demostración. No se cambió ningún dato.")

        password = os.environ.get("SPLITHOME_DEMO_PASSWORD", "")
        if len(password) < 12:
            raise CommandError("Define SPLITHOME_DEMO_PASSWORD con al menos 12 caracteres.")
        try:
            validate_password(password)
        except ValidationError as error:
            raise CommandError("La contraseña de demostración no cumple la política de Django.") from error

        usuarios = {}
        for cuenta in CUENTAS:
            usuario = usuarios_modelo.objects.create_user(
                username=f"demo-{cuenta}", email=correo_demo(cuenta),
                password=password, is_staff=cuenta == "plataforma",
            )
            usuarios[cuenta] = usuario
            EmailAddress.objects.create(user=usuario, email=usuario.email, verified=True, primary=True)
        usuarios["plataforma"].groups.add(grupo)

        roles = {
            "tarjeta": {"admin": Membresia.Rol.ADMINISTRADOR, "tarjeta": Membresia.Rol.MIEMBRO,
                        "saldo-cero": Membresia.Rol.MIEMBRO},
            "oxxo": {"saldo-cero": Membresia.Rol.ADMINISTRADOR, "oxxo": Membresia.Rol.MIEMBRO,
                      "admin": Membresia.Rol.MIEMBRO},
        }
        casas, miembros, categorias = {}, {}, {}
        for clave, nombre in CASAS.items():
            casa = Organizacion.objects.create(
                pk=uuid_demo(clave), slug=f"demo-{clave}", nombre=nombre,
                estado=Organizacion.Estado.APROBADA,
            )
            casas[clave] = casa
            miembros[clave] = {
                cuenta: Membresia.objects.create(organizacion=casa, usuario=usuarios[cuenta], rol=rol)
                for cuenta, rol in roles[clave].items()
            }
            categorias[clave] = {
                nombre: Categoria.objects.create(organizacion=casa, nombre=nombre) for nombre in CATEGORIAS
            }

        actual = timezone.localdate().replace(day=1)
        anterior = (actual - timedelta(days=1)).replace(day=1)
        dos_atras = (anterior - timedelta(days=1)).replace(day=1)
        gastos = [
            ("tarjeta", "Renta", "Renta compartida", dos_atras, 30000, Modalidad.IGUALES,
             Estado.APROBADO, "admin", [("admin", None), ("tarjeta", None)]),
            ("tarjeta", "Supermercado", "Compra individual de supermercado", dos_atras, 8900, Modalidad.EXACTOS,
             Estado.APROBADO, "admin", [("admin", Decimal("89.00"))]),
            ("tarjeta", "Servicios", "Servicios para revisar", anterior, 13250, Modalidad.PORCENTAJES,
             Estado.REVISION, "admin", [("admin", Decimal("65")), ("tarjeta", Decimal("35"))]),
            ("tarjeta", "Transporte", "Transporte devuelto", anterior, 4500, Modalidad.EXACTOS,
             Estado.DEVUELTO, "admin", [("admin", Decimal("45"))]),
            ("tarjeta", "Entretenimiento", "Entretenimiento en borrador", actual, 1900, Modalidad.IGUALES,
             Estado.BORRADOR, "admin", [("admin", None)]),
            ("oxxo", "Servicios", "Servicio compartido OXXO", anterior, 24000, Modalidad.PORCENTAJES,
             Estado.APROBADO, "saldo-cero", [("saldo-cero", Decimal("50")), ("oxxo", Decimal("50"))]),
            ("oxxo", "Otros", "Compra anulada", actual, 7000, Modalidad.IGUALES,
             Estado.ANULADO, "saldo-cero", [("saldo-cero", None)]),
        ]
        for numero, datos in enumerate(gastos, start=1):
            clave, categoria, descripcion, fecha, importe, modalidad, estado, autor, partes = datos
            self._crear_gasto(
                archivos_nuevos, numero, casas[clave], categorias[clave][categoria], miembros[clave],
                descripcion, fecha, importe, modalidad, estado, autor, partes,
            )
        return True

    def _crear_gasto(
        self, archivos, numero, casa, categoria, miembros, descripcion, fecha,
        importe, modalidad, estado, autor, partes,
    ):
        actor = miembros[autor]
        gasto = Gasto(
            pk=uuid_demo(f"gasto-{numero}"), organizacion=casa, categoria=categoria, autor=actor,
            pagador=actor, descripcion=f"Demo · {descripcion}", fecha=fecha, importe_centavos=importe,
            modalidad=modalidad, estado=estado,
        )
        extension, original, miniatura = ticket_demo(categoria.nombre, importe, fecha)
        carpeta = f"{casa.pk}/{gasto.pk}/demo"
        for campo, nombre, datos in (
            (gasto.ticket, f"ticket.{extension}", original), (gasto.miniatura, "miniatura.jpg", miniatura),
        ):
            campo.save(f"{carpeta}/{nombre}", ContentFile(datos), save=False)
            archivos.append((campo.storage, campo.name))
        gasto.save(force_insert=True)

        reparto = calcular_reparto(importe, modalidad, [(miembros[cuenta].pk, valor) for cuenta, valor in partes])
        Reparto.objects.bulk_create([
            Reparto(gasto=gasto, participante_id=id_, importe_centavos=cuota, puntos_porcentuales=peso)
            for id_, cuota, peso in reparto
        ])

        # Cargar historial ficticio sin disparar correos ni operaciones de pago.
        recorrido = [Estado.BORRADOR]
        if estado in (Estado.REVISION, Estado.APROBADO, Estado.DEVUELTO):
            recorrido.append(Estado.REVISION)
        if estado != recorrido[-1]:
            recorrido.append(estado)
        anterior = ""
        for nuevo in recorrido:
            CambioEstadoGasto.objects.create(
                gasto=gasto, actor=actor, anterior=anterior, nuevo=nuevo, comentario="Dato ficticio de demostración.",
            )
            anterior = nuevo
