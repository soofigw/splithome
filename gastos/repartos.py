from decimal import Decimal

from django.core.exceptions import ValidationError

from .models import Gasto


MAX_CENTAVOS = 999_999_999_999


def unidades_enteras(valor, mensaje, maximo=MAX_CENTAVOS):
    if not isinstance(valor, Decimal) or not valor.is_finite():
        raise ValidationError(mensaje)
    if not 0 < valor <= Decimal(maximo) / 100 or valor != valor.quantize(Decimal("0.01")):
        raise ValidationError(mensaje)
    return int(valor * 100)


def calcular_reparto(importe, modalidad, participantes):
    """Devuelve (membresía, centavos, centésimas de porcentaje), en orden de UUID."""
    if type(importe) is not int or not 0 < importe <= MAX_CENTAVOS:
        raise ValidationError("El importe debe ser positivo y tener como máximo dos decimales.")
    if not participantes:
        raise ValidationError("Selecciona al menos un participante.")
    claves = [identificador for identificador, _ in participantes]
    if len(set(claves)) != len(claves):
        raise ValidationError("Cada participante solo puede aparecer una vez.")

    ordenados = sorted(participantes, key=lambda participante: participante[0])
    if modalidad == Gasto.Modalidad.IGUALES:
        cuota, resto = divmod(importe, len(ordenados))
        return [(id_, cuota + int(indice < resto), None) for indice, (id_, _) in enumerate(ordenados)]
    if modalidad == Gasto.Modalidad.EXACTOS:
        mensaje = "Cada monto exacto debe ser positivo y tener hasta dos decimales."
        reparto = [(id_, unidades_enteras(valor, mensaje), None) for id_, valor in ordenados]
        if sum(centavos for _, centavos, _ in reparto) != importe:
            raise ValidationError("Los montos exactos deben sumar el importe del gasto.")
        return reparto
    if modalidad != Gasto.Modalidad.PORCENTAJES:
        raise ValidationError("Selecciona un tipo de reparto válido.")
    mensaje = "Cada porcentaje debe ser mayor a cero, hasta 100 y con máximo dos decimales."
    pesos = [(id_, unidades_enteras(valor, mensaje, 10000)) for id_, valor in ordenados]
    if sum(peso for _, peso in pesos) != 10000:
        raise ValidationError("Los porcentajes deben sumar exactamente 100 %.")
    partes = [(id_, peso, *divmod(importe * peso, 10000)) for id_, peso in pesos]
    sobrantes = importe - sum(cuota for _, _, cuota, _ in partes)
    prioridad = sorted(partes, key=lambda parte: (-parte[3], parte[0]))
    ajustados = {id_ for id_, _, _, _ in prioridad[:sobrantes]}
    return [(id_, cuota + int(id_ in ajustados), peso) for id_, peso, cuota, _ in partes]
