from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from cuentas.presentacion import nombre_persona
from organizaciones.models import MEMBRESIA_HABILITADA

from .archivos import preparar_ticket
from .envios import id_del_envio, nuevo_envio
from .models import Categoria, Gasto
from .repartos import calcular_reparto, unidades_enteras


class EleccionMembresia(forms.ModelChoiceField):
    def label_from_instance(self, membresia):
        return nombre_persona(membresia.usuario)


class EleccionParticipantes(forms.ModelMultipleChoiceField):
    def clean(self, value):
        if value and len(set(value)) != len(value):
            raise ValidationError("Cada participante solo puede aparecer una vez.")
        return super().clean(value)


class FormularioGasto(forms.Form):
    descripcion = forms.CharField(label="Descripción", max_length=200)
    categoria = forms.ModelChoiceField(label="Categoría", queryset=Categoria.objects.none())
    fecha = forms.DateField(label="Fecha", widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    importe = forms.DecimalField(
        label="Importe (MXN)", min_value=Decimal("0.01"), max_digits=12, decimal_places=2
    )
    pagador = EleccionMembresia(label="Quién pagó", queryset=None)
    modalidad = forms.ChoiceField(label="Tipo de reparto", choices=Gasto.Modalidad.choices)
    participantes = EleccionParticipantes(label="Participantes", queryset=None, widget=forms.CheckboxSelectMultiple)
    ticket = forms.FileField(
        label="Ticket", required=False, help_text="JPEG, PNG, WebP o PDF de hasta 5 MB.",
        widget=forms.FileInput(attrs={"accept": "image/jpeg,image/png,image/webp,application/pdf"}),
    )

    def __init__(self, *args, membresia, gasto=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.gasto = gasto
        self.membresia = membresia
        casa = membresia.organizacion
        repartos = {r.participante_id: r for r in gasto.repartos.all()} if gasto else {}
        categorias = Q(activa=True)
        integrantes = MEMBRESIA_HABILITADA
        if gasto:
            categorias |= Q(pk=gasto.categoria_id)
            if gasto.estado == Gasto.Estado.APROBADO:
                integrantes |= Q(pk__in=[gasto.pagador_id, *repartos])
                self.fields["comentario"] = forms.CharField(label="Motivo de la corrección", max_length=500)
            self.initial.update(
                descripcion=gasto.descripcion, categoria=gasto.categoria_id, fecha=gasto.fecha,
                importe=Decimal(gasto.importe_centavos) / 100, pagador=gasto.pagador_id,
                modalidad=gasto.modalidad, participantes=list(repartos),
            )
        else:
            self.fields["envio"] = forms.CharField(widget=forms.HiddenInput, max_length=300)
            if not self.is_bound:
                self.initial["envio"] = nuevo_envio(membresia)
            self.initial.update(
                fecha=timezone.localdate(), pagador=membresia.pk,
                modalidad=Gasto.Modalidad.IGUALES, participantes=[membresia.pk],
            )

        self.fields["categoria"].queryset = Categoria.objects.filter(categorias, organizacion=casa)
        miembros = casa.membresias.filter(integrantes).select_related("usuario").order_by("usuario__email", "pk")
        self.fields["pagador"].queryset = miembros
        self.fields["participantes"].queryset = miembros
        self.fields["ticket"].required = not (gasto and gasto.ticket)
        self.filas = []
        self.personas = list(miembros)
        self.fields["participantes"].widget.choices = [
            (miembro.pk, nombre_persona(miembro.usuario)) for miembro in self.personas
        ]
        for miembro in self.personas:
            clave = f"valor_{miembro.pk}"
            self.fields[clave] = forms.DecimalField(
                label=f"Valor del reparto para {nombre_persona(miembro.usuario)}", required=False,
                min_value=Decimal("0.01"), max_digits=12, decimal_places=2,
            )
            reparto = repartos.get(miembro.pk)
            if reparto and gasto.modalidad != Gasto.Modalidad.IGUALES:
                valor = reparto.puntos_porcentuales if gasto.modalidad == Gasto.Modalidad.PORCENTAJES else (
                    reparto.importe_centavos
                )
                self.initial[clave] = Decimal(valor) / 100
            self.filas.append(self[clave])

    def filas_participantes(self):
        return zip(self["participantes"], self.filas, self.personas, strict=True)

    def clean_envio(self):
        return id_del_envio(self.cleaned_data["envio"], self.membresia)

    def clean_ticket(self):
        ticket = self.cleaned_data["ticket"]
        return preparar_ticket(ticket) if ticket else None

    def clean(self):
        datos = super().clean()
        if self.errors:
            return datos
        modalidad = datos["modalidad"]
        seleccionados = [
            (miembro.pk, datos[f"valor_{miembro.pk}"]) for miembro in datos["participantes"]
        ]
        importe = unidades_enteras(datos["importe"], "Ingresa un importe válido.")
        calcular_reparto(importe, modalidad, seleccionados)
        self.valores_gasto = {
            "descripcion": datos["descripcion"], "fecha": datos["fecha"],
            "categoria_id": datos["categoria"].pk, "pagador_id": datos["pagador"].pk,
            "importe_centavos": importe, "modalidad": modalidad, "participantes": seleccionados,
            "comentario": datos.get("comentario", ""), "ticket_preparado": datos["ticket"],
        }
        return datos


class FormularioFiltros(forms.Form):
    q = forms.CharField(label="Buscar", max_length=120, required=False)
    categoria = forms.ModelChoiceField(label="Categoría", queryset=Categoria.objects.none(), required=False)
    estado = forms.ChoiceField(label="Estado", choices=[("", "Todos"), *Gasto.Estado.choices], required=False)
    pagador = EleccionMembresia(label="Pagador", queryset=None, required=False)
    desde = forms.DateField(label="Desde", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    hasta = forms.DateField(label="Hasta", required=False, widget=forms.DateInput(attrs={"type": "date"}))

    def __init__(self, *args, organizacion, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["categoria"].queryset = Categoria.objects.filter(organizacion=organizacion)
        self.fields["pagador"].queryset = organizacion.membresias.select_related("usuario").order_by("usuario__email")

    def clean(self):
        datos = super().clean()
        if datos.get("desde") and datos.get("hasta") and datos["desde"] > datos["hasta"]:
            self.add_error("hasta", "La fecha final debe ser igual o posterior a la inicial.")
        return datos


class FormularioCategoria(forms.Form):
    nombre = forms.CharField(label="Nombre", max_length=80)
    activa = forms.BooleanField(label="Disponible para nuevos gastos", required=False, initial=True)
