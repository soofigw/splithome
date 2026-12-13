from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image, ImageDraw, ImageFont

from .archivos import preparar_ticket
from .models import Gasto


Estado = Gasto.Estado
Modalidad = Gasto.Modalidad


@dataclass(frozen=True)
class Consumo:
    mes: int
    dia: int
    categoria: str
    descripcion: str
    pagador: str
    conceptos: tuple
    participantes: tuple
    modalidad: str = Modalidad.IGUALES
    estado: str = Estado.APROBADO

    @property
    def fecha(self):
        return date(2026, self.mes, self.dia)

    @property
    def importe(self):
        return int(sum(pesos for _, pesos in self.conceptos) * 100)

    @property
    def partes(self):
        if self.modalidad == Modalidad.IGUALES:
            return [(persona, None) for persona in self.participantes]
        return [(persona, Decimal(valor)) for persona, valor in self.participantes]


LAGUNA = ("sofia", "valeria", "diego", "andrea")
MAGNOLIA = ("camila", "daniel", "mariana")
DISTRIBUCION_CUARTOS = (("camila", 45), ("daniel", 30), ("mariana", 25))

# El ajuste manual histórico parte de una propuesta real de $8.50.
BOLSA = Consumo(10, 2, "Supermercado", "Bolsa reutilizable del súper", "valeria",
                (("Bolsa reutilizable", Decimal("8.50")),), ("diego",))

GASTOS_LAGUNA = (
    BOLSA,
    Consumo(10, 3, "Renta", "Renta de octubre", "sofia", (("Renta del departamento", 8000),), LAGUNA),
    Consumo(10, 9, "Servicios", "Agua de octubre", "sofia", (("Consumo del departamento", 130),), LAGUNA),
    Consumo(10, 16, "Supermercado", "Despensa para los parciales", "valeria",
            (("Abarrotes", 310), ("Fruta y verdura", 215), ("Café y pan", 175)),
            ("sofia", "valeria", "diego")),
    Consumo(10, 24, "Compras compartidas", "Extensión duplicada", "diego",
            (("Extensión eléctrica", 219),), ("sofia", "diego"), estado=Estado.ANULADO),
    Consumo(11, 2, "Renta", "Renta de noviembre", "andrea", (("Renta del departamento", 8000),), LAGUNA),
    Consumo(11, 9, "Servicios", "Electricidad de noviembre", "diego",
            (("Energía del periodo", 612), ("Cargo de suministro", 148)), ("sofia", "valeria", "diego")),
    Consumo(11, 15, "Limpieza", "Limpieza de cocina", "sofia",
            (("Desengrasante", 92), ("Fibra y paños", 78), ("Jabón para trastes", 100)),
            ("sofia", "valeria", "diego")),
    Consumo(11, 26, "Compras compartidas", "Adaptador para la cocina", "valeria",
            (("Adaptador", 145),), ("sofia", "valeria"), estado=Estado.DEVUELTO),
    Consumo(12, 1, "Renta", "Renta", "diego", (("Renta del departamento", 8000),), LAGUNA),
    Consumo(12, 3, "Servicios", "Electricidad CFE", "sofia",
            (("Energía del periodo", 698), ("Cargo de suministro", 162)), LAGUNA),
    Consumo(12, 4, "Servicios", "Gas LP", "diego", (("Recarga de cilindro", 650),),
            (("sofia", 150), ("valeria", 150), ("diego", 150), ("andrea", 200)), Modalidad.EXACTOS),
    Consumo(12, 5, "Servicios", "Internet", "valeria", (("Plan mensual de internet", 550),),
            (("sofia", 25), ("valeria", 25), ("diego", 20), ("andrea", 30)), Modalidad.PORCENTAJES),
    Consumo(12, 7, "Servicios", "Agua", "sofia", (("Cuota y consumo de agua", 170),), LAGUNA),
    Consumo(12, 9, "Supermercado", "Supermercado", "valeria",
            (("Frutas y verduras", 420), ("Abarrotes", 695), ("Lácteos y huevos", 485), ("Proteínas", 850)),
            (("sofia", 450), ("valeria", 450), ("diego", 450), ("andrea", 1100)), Modalidad.EXACTOS),
    Consumo(12, 11, "Comidas compartidas", "Pizza del viernes", "valeria",
            (("Dos pizzas familiares", 570), ("Bebidas", 80), ("Entrega", 30)), LAGUNA),
    Consumo(12, 12, "Limpieza", "Productos de limpieza", "diego",
            (("Jabón y desinfectante", 166), ("Bolsas y esponjas", 134)), LAGUNA),
    Consumo(12, 12, "Compras compartidas", "Juego de vasos para el depa", "valeria",
            (("Juego de vasos", 245),), ("sofia", "valeria"), estado=Estado.REVISION),
    Consumo(12, 13, "Compras compartidas", "Focos para el pasillo", "diego",
            (("Dos focos LED", 138),), ("sofia", "diego"), estado=Estado.BORRADOR),
)

GASTOS_MAGNOLIA = (
    Consumo(10, 2, "Renta", "Renta de octubre", "camila", (("Renta del departamento", 11800),),
            DISTRIBUCION_CUARTOS, Modalidad.PORCENTAJES),
    Consumo(10, 8, "Servicios", "Cambio de cilindro de gas", "daniel",
            (("Recarga de gas LP", 710),), ("camila", "daniel")),
    Consumo(10, 18, "Supermercado", "Compra de despensa de octubre", "camila",
            (("Abarrotes y cereales", 510), ("Frutas y verduras", 350), ("Lácteos", 280)), ("camila", "daniel")),
    Consumo(10, 26, "Compras compartidas", "Soporte para cortinas duplicado", "daniel",
            (("Soporte y tornillos", 390),), ("camila", "daniel"), estado=Estado.ANULADO),
    Consumo(11, 2, "Renta", "Renta de noviembre", "daniel", (("Renta del departamento", 12000),),
            DISTRIBUCION_CUARTOS, Modalidad.PORCENTAJES),
    Consumo(11, 7, "Servicios", "Internet de noviembre", "camila",
            (("Plan mensual", 690),), ("camila", "daniel")),
    Consumo(11, 14, "Limpieza", "Insumos para el baño", "daniel",
            (("Limpiador y cloro", 220), ("Papel y paños", 145)), ("camila", "daniel")),
    Consumo(11, 24, "Compras compartidas", "Bombillas sin comprobante legible", "daniel",
            (("Paquete de focos", 189),), ("camila", "daniel"), estado=Estado.DEVUELTO),
    Consumo(12, 1, "Renta", "Renta", "mariana", (("Renta del departamento", 12000),),
            DISTRIBUCION_CUARTOS, Modalidad.PORCENTAJES),
    Consumo(12, 3, "Servicios", "Electricidad", "camila", (("Energía", 1040), ("Suministro", 230)),
            (("camila", 490), ("daniel", 380), ("mariana", 400)), Modalidad.EXACTOS),
    Consumo(12, 4, "Servicios", "Gas LP", "daniel", (("Recarga de gas LP", 740),),
            (("camila", 280), ("daniel", 260), ("mariana", 200)), Modalidad.EXACTOS),
    Consumo(12, 5, "Servicios", "Internet para trabajo remoto", "camila", (("Plan de fibra", 690),),
            (("camila", 40), ("daniel", 30), ("mariana", 30)), Modalidad.PORCENTAJES),
    Consumo(12, 7, "Servicios", "Agua", "daniel", (("Cuota y consumo de agua", 230),),
            (("camila", 80), ("daniel", 80), ("mariana", 70)), Modalidad.EXACTOS),
    Consumo(12, 8, "Supermercado", "Despensa para la quincena", "daniel",
            (("Abarrotes", 980), ("Verduras y fruta", 750), ("Carnes y huevos", 1230), ("Lácteos", 600)),
            (("camila", 1010), ("daniel", 1000), ("mariana", 1550)), Modalidad.EXACTOS),
    Consumo(12, 10, "Limpieza", "Limpieza del departamento", "camila",
            (("Detergente", 195), ("Desinfectante", 135), ("Bolsas y fibras", 150)),
            (("camila", 150), ("daniel", 150), ("mariana", 180)), Modalidad.EXACTOS),
    Consumo(12, 11, "Compras compartidas", "Organizador y repisa de cocina", "daniel",
            (("Organizador de cocina", 750), ("Repisa", 510)),
            (("camila", 417), ("daniel", 400), ("mariana", 443)), Modalidad.EXACTOS),
    Consumo(12, 12, "Comidas compartidas", "Tacos para la cena", "daniel",
            (("Orden de tacos y bebidas", 468),), ("camila", "daniel"), estado=Estado.REVISION),
    Consumo(12, 13, "Compras compartidas", "Charola para llaves", "camila",
            (("Charola", 195),), ("camila", "daniel"), estado=Estado.BORRADOR),
)


def preparar_recibo(consumo, casa, folio):
    imagen = Image.new("RGB", (700, 625), "#e7e5df")
    dib = ImageDraw.Draw(imagen)
    titulo, texto, pequeño = (ImageFont.load_default(size=n) for n in (31, 21, 17))
    tinta = "#27312d"
    dib.rounded_rectangle((31, 27, 672, 607), radius=15, fill="#d3d1c8")
    dib.rounded_rectangle((24, 19, 664, 599), radius=14, fill="#fffdf6", outline="#d5d1c3", width=2)
    tipo = {
        "Servicios": "RECIBO DE SERVICIO",
        "Renta": "COMPROBANTE DE RENTA",
    }.get(consumo.categoria, "TICKET DE COMPRA")
    dib.text((55, 45), tipo, fill=tinta, font=titulo)
    dib.text((55, 90), consumo.descripcion, fill=tinta, font=texto)
    dib.text((55, 128), f"{casa}   ·   {consumo.fecha:%d/%m/%Y}", fill=tinta, font=pequeño)
    dib.text((55, 154), f"Folio de muestra: {folio}", fill=tinta, font=pequeño)
    dib.line((55, 191, 630, 191), fill="#6b7d73", width=2)
    dib.text((55, 205), "CONCEPTO", fill="#53665b", font=pequeño)
    dib.text((630, 205), "IMPORTE", anchor="ra", fill="#53665b", font=pequeño)
    for indice, (concepto, pesos) in enumerate(consumo.conceptos):
        y = 244 + indice * 38
        dib.text((55, y), concepto, fill=tinta, font=texto)
        dib.text((630, y), f"${Decimal(pesos):,.2f}", anchor="ra", fill=tinta, font=texto)
    dib.line((55, 409, 630, 409), fill="#6b7d73", width=2)
    dib.text((55, 429), "TOTAL MXN", fill=tinta, font=titulo)
    dib.text((630, 429), f"${Decimal(consumo.importe) / 100:,.2f}", anchor="ra", fill=tinta, font=titulo)
    dib.rounded_rectangle((54, 503, 631, 563), radius=9, fill="#f0e4d5")
    dib.text((342, 533), "DEMOSTRACIÓN · SIN VALIDEZ FISCAL", anchor="mm", fill="#64371d", font=texto)
    salida = BytesIO()
    imagen.save(salida, format="PNG")
    return preparar_ticket(SimpleUploadedFile("recibo.png", salida.getvalue(), content_type="image/png"))
