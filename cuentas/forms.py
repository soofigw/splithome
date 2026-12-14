from allauth.account.forms import SignupForm
from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserChangeForm, UserCreationForm


class FormularioCreacionUsuario(UserCreationForm):
    class Meta:
        model = get_user_model()
        fields = ("email", "username")


class FormularioCambioUsuario(UserChangeForm):
    class Meta:
        model = get_user_model()
        fields = ("email", "username")


def _campo_nombre(campo, etiqueta, autocomplete):
    return get_user_model()._meta.get_field(campo).formfield(
        label=etiqueta,
        widget=forms.TextInput(attrs={"autocomplete": autocomplete}),
    )


class FormularioPerfil(forms.Form):
    first_name = _campo_nombre("first_name", "Nombre", "given-name")
    last_name = _campo_nombre("last_name", "Apellidos", "family-name")


class FormularioRegistro(SignupForm):
    first_name = _campo_nombre("first_name", "Nombre (opcional)", "given-name")
    last_name = _campo_nombre("last_name", "Apellidos (opcional)", "family-name")
    field_order = ["first_name", "last_name", "email", "password1", "password2"]
