from decimal import Decimal as D

from .demo_roommates import Consumo, Estado, Modalidad


TRES = ("sofia", "valeria", "diego")

# El número de cada entrada se usa para el UUID. Las compras complementan el
# historial original, desde la primera semana de octubre hasta el 13 de diciembre.
CONSUMOS_DEPA304 = {
    101: Consumo(10, 5, "Servicios", "Dos garrafones para la semana", "diego",
                 (("Dos recargas de agua", 96),), ("sofia", "diego")),
    102: Consumo(10, 10, "Supermercado", "Despensa del sábado por la mañana", "sofia",
                 (("Fruta y verdura", D("268.50")), ("Huevo y lácteos", 210), ("Abarrotes", 210)), TRES),
    103: Consumo(10, 12, "Servicios", "Internet de octubre", "sofia", (("Plan mensual", 550),),
                 (("sofia", "183.34"), ("valeria", "183.33"), ("diego", "183.33")), Modalidad.EXACTOS),
    104: Consumo(10, 23, "Comidas compartidas", "Tacos y aguas del mercado", "valeria",
                 (("Tacos y quesadillas", 350), ("Aguas frescas", D("71.80"))), ("sofia", "valeria")),
    105: Consumo(10, 23, "Supermercado", "Pan, leche y fruta para el fin de semana", "valeria",
                 (("Pan de caja", D("54.90")), ("Leche", 59), ("Plátano y manzana", D("86.30"))),
                 ("sofia", "valeria")),
    106: Consumo(10, 29, "Supermercado", "Despensa para cerrar octubre", "sofia",
                 (("Abarrotes", D("289.80")), ("Frutas y verduras", D("209.50")), ("Proteínas", 290)), TRES),
    107: Consumo(11, 5, "Supermercado", "Súper para cocinar entre semana", "diego",
                 (("Abarrotes", D("235.40")), ("Verduras", 180), ("Pollo y huevo", 220)), ("sofia", "diego")),
    108: Consumo(11, 8, "Mantenimiento", "Reparación de la fuga bajo la tarja", "sofia",
                 (("Manguera, empaque y sellador", D("398.40")), ("Visita y reparación", 750)),
                 (("sofia", "400.00"), ("valeria", "240.00"), ("diego", "508.40")), Modalidad.EXACTOS),
    109: Consumo(11, 12, "Supermercado", "Despensa de la segunda semana", "sofia",
                 (("Frutas y verduras", D("238.70")), ("Proteínas", 315), ("Abarrotes", 175)), TRES),
    110: Consumo(11, 19, "Supermercado", "Súper de noviembre, semana tres", "valeria",
                 (("Tortillas y verduras", D("155.63")), ("Lácteos", D("103.90")), ("Abarrotes", 315)), TRES),
    111: Consumo(11, 21, "Servicios", "Recarga de gas de noviembre", "sofia",
                 (("Recarga de cilindro", 640),),
                 (("sofia", 240), ("valeria", 200), ("diego", 200)), Modalidad.EXACTOS),
    112: Consumo(11, 26, "Supermercado", "Despensa del jueves por la tarde", "sofia",
                 (("Abarrotes", D("258.50")), ("Frutas y verduras", 190), ("Huevo y queso", 210)), TRES),
    113: Consumo(11, 29, "Mantenimiento", "Cambio de cerradura y copias de llaves", "sofia",
                 (("Cilindro de la cerradura", D("675.60")), ("Instalación y copias", 600)),
                 (("sofia", "350.00"), ("valeria", "300.00"), ("diego", "625.60")), Modalidad.EXACTOS),
    114: Consumo(12, 4, "Servicios", "Garrafones para el fin de semana", "diego",
                 (("Recargas a domicilio", D("99.50")), ("Entrega", 10)), ("sofia", "diego")),
    115: Consumo(12, 6, "Supermercado", "Despensa para la primera semana de diciembre", "sofia",
                 (("Abarrotes", D("355.35")), ("Frutas y verduras", D("215.50")), ("Proteínas y lácteos", 350)),
                 TRES),
    116: Consumo(12, 10, "Comidas compartidas", "Pedido de tacos al llegar tarde", "sofia",
                 (("Tacos y guarniciones", D("348.90")), ("Entrega", 50)), ("sofia", "diego")),
    117: Consumo(12, 12, "Limpieza", "Jabón y fibras para la cocina", "valeria",
                 (("Jabón para trastes", D("97.60")), ("Fibras y paños", 87)), ("sofia", "valeria")),
    118: Consumo(12, 13, "Compras compartidas", "Taquetes para la repisa del pasillo", "valeria",
                 (("Taquetes y tornillos", D("86.50")),), ("sofia", "valeria"), estado=Estado.BORRADOR),
}

APUNTES = {
    "Reparación de la fuga bajo la tarja": "La manguera ya goteaba al abrir la llave. Incluí la pieza y la visita.",
    "Cambio de cerradura y copias de llaves": "El cilindro se atoraba y nos quedamos con una sola llave que giraba bien.",
    "Pedido de tacos al llegar tarde": "Diego y yo pedimos cena al salir tarde. La entrega viene en el mismo ticket.",
    "Taquetes para la repisa del pasillo": "Compré los taquetes porque la repisa se está separando del muro.",
}
