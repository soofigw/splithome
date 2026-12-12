from io import BytesIO
from os.path import abspath

from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.utils.deconstruct import deconstructible
from django.conf import settings
from PIL import Image, ImageOps
from pypdf import PdfReader
from pypdf.errors import PyPdfError


MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELES = 25_000_000
EXTENSIONES_IMAGEN = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
TIPOS_ARCHIVO = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp", "pdf": "application/pdf"}


@deconstructible
class AlmacenPrivado(FileSystemStorage):
    @property
    def location(self):
        return abspath(settings.ARCHIVOS_PRIVADOS_ROOT)

    def url(self, name):
        raise NotImplementedError("Los tickets se sirven mediante una vista autorizada.")


def preparar_ticket(archivo):
    if not 0 < archivo.size <= MAX_BYTES:
        raise ValidationError("El ticket debe pesar entre 1 byte y 5 MB.")

    extension = archivo.name.rsplit(".", 1)[-1].lower()
    extension = "jpg" if extension == "jpeg" else extension
    tipo = archivo.content_type
    if extension not in TIPOS_ARCHIVO or tipo not in (
        TIPOS_ARCHIVO[extension], "application/octet-stream", None
    ):
        raise ValidationError("Usa una fotografía JPEG, PNG o WebP, o un documento PDF.")

    contenido = archivo.read()
    if len(contenido) > MAX_BYTES:
        raise ValidationError("El ticket debe pesar como máximo 5 MB.")
    if extension == "pdf":
        try:
            pdf = PdfReader(BytesIO(contenido), strict=True)
            if not contenido.startswith(b"%PDF-") or pdf.is_encrypted or not pdf.pages:
                raise ValidationError("El ticket debe ser un PDF válido, sin contraseña y con páginas.")
        except (PyPdfError, ValueError, RecursionError, OSError, EOFError, TypeError, IndexError) as error:
            raise ValidationError("El archivo PDF está dañado o no es válido.") from error
        return extension, contenido, None

    try:
        with Image.open(BytesIO(contenido)) as imagen:
            if (
                EXTENSIONES_IMAGEN.get(imagen.format) != extension
                or imagen.width * imagen.height > MAX_PIXELES
                or getattr(imagen, "is_animated", False)
            ):
                raise ValidationError("El formato de la imagen no coincide o excede 25 megapíxeles.")
            imagen.verify()
        with Image.open(BytesIO(contenido)) as imagen:
            miniatura = ImageOps.exif_transpose(imagen).convert("RGB")
            miniatura.thumbnail((640, 480))
            salida = BytesIO()
            miniatura.save(salida, format="JPEG", quality=85)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValidationError("La imagen está dañada o no es válida.") from error
    return extension, contenido, salida.getvalue()
