from uuid import UUID, uuid4

from django.core import signing
from django.core.exceptions import ValidationError


FIRMA_ALTA = "gastos.alta.v1"


def nuevo_envio(membresia):
    return signing.dumps([str(membresia.pk), str(membresia.organizacion_id), str(uuid4())], salt=FIRMA_ALTA)


def id_del_envio(token, membresia):
    try:
        miembro, casa, identificador = signing.loads(token, salt=FIRMA_ALTA)
        if (miembro, casa) == (str(membresia.pk), str(membresia.organizacion_id)):
            return UUID(identificador)
    except (signing.BadSignature, ValueError, TypeError):
        pass
    raise ValidationError("El formulario no es válido. Abre Nuevo gasto e inténtalo de nuevo.")
