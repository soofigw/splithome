from django import forms

from .models import Membresia, Organizacion


class FormularioOrganizacion(forms.ModelForm):
    class Meta:
        model = Organizacion
        fields = ["nombre", "slug"]
        labels = {"nombre": "Nombre de la casa", "slug": "Identificador de la casa"}
        help_texts = {"slug": "Se usa en la dirección de la casa. Ejemplo: casa-centro."}

    def clean_slug(self):
        return self.cleaned_data["slug"].lower()


class FormularioInvitacion(forms.Form):
    correo = forms.EmailField(label="Correo electrónico")
    rol = forms.ChoiceField(label="Rol en la casa", choices=Membresia.Rol.choices)
